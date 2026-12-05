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


def avatar_field(user):
    """The first populated ImageField for ``user``, or ``None``.

    A picture can be saved from the account form (``User.image``), the legacy
    profile row (``UserProfile.image``), or the staff/teacher record the person
    was created through (``StaffRecord.photo`` / ``Teacher.photo``). The header
    used to read only the first two, so a school admin or staff member whose
    photo lived on their staff record showed a blank avatar even though the
    picture was stored. Every source is checked, in that order.
    """
    if not user:
        return None
    sources = ((None, "image"), ("userprofile", "image"),
               ("staff_record", "photo"), ("teacher", "photo"))
    for relation, attribute in sources:
        try:
            owner = user if relation is None else getattr(user, relation, None)
            field = getattr(owner, attribute, None) if owner else None
        except Exception:
            field = None
        if not field:
            continue
        try:
            if field.storage.exists(field.name):
                return field
        except (ValueError, OSError, AttributeError):
            continue
    return None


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
    except (ValueError, OSError, AttributeError):
        return hashlib.md5(str(field.name).encode("utf-8")).hexdigest()[:16]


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
    except (ValueError, OSError, AttributeError):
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
