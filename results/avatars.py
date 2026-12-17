"""Profile-picture helpers shared by the avatar view and template filters.

Uploaded pictures live in two places depending on which screen saved them
(``User.image`` from Edit Profile, ``UserProfile.image`` from the staff
record flow) and MEDIA_ROOT is not publicly served on every deployment.
Everything that needs a picture therefore goes through here: the avatar
endpoint streams the bytes, and the templates link to that endpoint instead
of base64-encoding the file into every page.
"""
import hashlib
import io
import os

MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}


def _record_photos(user):
    """Photos stored on the person's teacher, staff or student record.

    The same person can be saved from three screens (Edit Profile, Add
    Teacher, Add Staff) and each one keeps its own picture field. The profile
    picture therefore falls back to the record before giving up.
    """
    for accessor in ("teacher", "staff_record", "student_profile"):
        try:
            person = getattr(user, accessor)
        except Exception:
            continue
        field = getattr(person, "photo", None)
        if field:
            yield field


_UNSET = object()


def user_with_records(user):
    """The same login with its picture-bearing rows loaded in one SELECT.

    ``avatar_field`` must look at ``UserProfile``, ``Teacher``, ``StaffRecord``
    and the student portal row, and the header's greeting reads the staff and
    profile names as well. Read one at a time they cost three queries on every
    page for a login with no picture, which is most of them. One
    ``select_related`` answers all of them, once per request.
    """
    if not getattr(user, "pk", None):
        return user
    try:
        from .feature_access import memo

        return memo(("photo_records", user.pk),
                    lambda: _load_user_with_records(user))
    except Exception:
        return _load_user_with_records(user)


def _load_user_with_records(user):
    relations = ("userprofile", "teacher", "staff_record", "student_profile")
    cache = getattr(getattr(user, "_state", None), "fields_cache", {})
    if all(relation in cache for relation in relations):
        # SessionUserBackend already loaded every picture-bearing row.
        return user
    try:
        from django.contrib.auth import get_user_model

        return (get_user_model().objects
                .select_related(*relations)
                .get(pk=user.pk))
    except Exception:
        return user


def avatar_field(user):
    """The first populated ImageField for ``user``, or ``None``.

    Memoised for the rest of the request: the header and the picture URL ask
    for the same login's picture, and template filters can be called with a
    fresh instance of that login each time.
    """
    if not user:
        return None
    pk = getattr(user, "pk", None)
    if not pk:
        return _avatar_field(user)
    try:
        from .feature_access import memo

        return memo(("avatar", pk), lambda: _avatar_field(user))
    except Exception:
        return _avatar_field(user)


def _avatar_field(user):
    """Uncached body of :func:`avatar_field`."""
    cached = getattr(user, "_avatar_field_cache", _UNSET)
    if cached is not _UNSET:
        return cached
    source = user_with_records(user)
    candidates = [getattr(source, "image", None)]
    try:
        candidates.append(getattr(getattr(source, "userprofile"), "image", None))
    except Exception:
        pass
    candidates.extend(_record_photos(source))
    field = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            if candidate.storage.exists(candidate.name):
                field = candidate
                break
        except (ValueError, OSError, AttributeError):
            continue
    try:
        user._avatar_field_cache = field
    except (AttributeError, TypeError):
        pass
    return field


def avatar_bytes(user):
    """``(payload, mime_type)`` for the user's picture, or ``None``."""
    field = avatar_field(user)
    if not field:
        return None
    try:
        with field.open("rb") as handle:
            payload = handle.read()
    except (ValueError, OSError, AttributeError):
        return None
    suffix = os.path.splitext(field.name)[1].lower()
    return payload, MIME_BY_SUFFIX.get(suffix, "image/jpeg")


def avatar_version(user):
    """Cache key that changes whenever the picture file changes.

    The avatar URL used to be the same string for every account. A browser
    therefore served the previous account's photo after switching user, and
    kept showing the old picture for an hour after a fresh upload. The token
    is derived from the file itself, so a new upload is a new URL.
    """
    field = avatar_field(user)
    if field is None:
        return ""
    try:
        stat = os.stat(field.path)
        return f"{stat.st_mtime_ns:x}{stat.st_size:x}"
    except (ValueError, OSError, AttributeError, NotImplementedError):
        # A bucket file has no local path. Its name is still unique per
        # upload, so a new picture is a new URL.
        return hashlib.md5(str(field.name).encode("utf-8")).hexdigest()[:16]


def avatar_url(user):
    """Cacheable URL that streams *this* user's picture, or "".

    One helper for the template filter and for views that build a list of
    people, so a list never falls back to the signed-in user's photo.
    """
    if user is None or not getattr(user, "pk", None):
        return ""
    if avatar_field(user) is None:
        return ""
    from django.urls import reverse

    version = avatar_version(user)
    url = reverse("user_avatar", args=[user.pk])
    return f"{url}?v={version}" if version else url


def _existing_image(field):
    """The ImageField itself when its file really exists, else ``None``."""
    if not field:
        return None
    try:
        if not field.storage.exists(field.name):
            return None
    except (ValueError, OSError, AttributeError):
        return None
    return field


def person_photo_field(person):
    """Portrait stored on a Student, Teacher, StaffRecord or staff account.

    Elections nominate people who already exist in the school records, so the
    ballot reuses the picture uploaded for that record instead of asking for a
    second photo.
    """
    if person is None:
        return None
    field = _existing_image(getattr(person, "photo", None))
    if field is not None:
        return field
    if hasattr(person, "username"):
        return avatar_field(person)
    return None


def person_avatar_url(person):
    """Picture URL for a person who may be a login, a teacher or a staff row."""
    if hasattr(person, "username"):
        url = avatar_url(person)
        if url:
            return url
    return person_photo_url(person)


def person_photo_url(person):
    """URL for a person's stored portrait, or "" when there is none."""
    field = person_photo_field(person)
    if field is None:
        return ""
    try:
        return field.url
    except (ValueError, OSError, AttributeError):
        return ""


# Header avatars render at 32-56 px; a full 12-megapixel phone photo is a
# pointless download on every visit. Thumbnails are made once and cached next
# to the original, keyed by the source file's version.
THUMB_EDGE = 192
THUMB_DIRNAME = ".avatar_cache"


def _thumb_dir(field):
    try:
        return os.path.join(os.path.dirname(field.path), THUMB_DIRNAME)
    except (ValueError, OSError, AttributeError, NotImplementedError):
        return None


def avatar_thumbnail(user):
    """``(payload, mime_type)`` for a small JPEG of the picture, or ``None``.

    Falls back to the original bytes whenever Pillow cannot read the file, so
    an unusual upload still shows a picture instead of a broken image.
    """
    field = avatar_field(user)
    if field is None:
        return None
    version = avatar_version(user)
    if not version:
        return avatar_bytes(user)
    directory = _thumb_dir(field)
    target = None
    if directory:
        target = os.path.join(directory, f"u{getattr(user, 'pk', 'x')}-{version}.jpg")
        try:
            with open(target, "rb") as cached:
                return cached.read(), "image/jpeg"
        except OSError:
            pass
    data = avatar_bytes(user)
    if not data:
        return None
    payload, mime = data
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(payload)) as picture:
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((THUMB_EDGE, THUMB_EDGE))
            if picture.mode not in ("RGB", "L"):
                background = Image.new("RGB", picture.size, (255, 255, 255))
                if picture.mode in ("RGBA", "LA"):
                    background.paste(picture, mask=picture.split()[-1])
                else:
                    background.paste(picture)
                picture = background
            buffer = io.BytesIO()
            picture.convert("RGB").save(buffer, format="JPEG", quality=82, optimize=True)
            thumb = buffer.getvalue()
    except Exception:
        return payload, mime
    if len(thumb) >= len(payload) and mime in ("image/jpeg", "image/png", "image/webp"):
        return payload, mime
    if target:
        try:
            os.makedirs(directory, exist_ok=True)
            with open(target, "wb") as out:
                out.write(thumb)
        except OSError:
            pass
    return thumb, "image/jpeg"
