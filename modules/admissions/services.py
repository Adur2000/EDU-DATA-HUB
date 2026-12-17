"""Admissions domain services: Google Forms ingestion, lifecycle and enrolment.

Everything that changes an application's status, creates a student record or
verifies a payment lives here so the rules are enforced in one place for the
dashboard, the public application form and the Google Forms endpoint.
"""

import base64
import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import (
    APPLICATION_STATUSES,
    LOCKED_STATUSES,
    SOURCE_GOOGLE_FORMS,
    SOURCE_NATIVE,
    STATUS_APPROVED,
    STATUS_DOCUMENTS_REQUIRED,
    STATUS_ENROLLED,
    STATUS_ENQUIRY,
    STATUS_LABELS,
    STATUS_OFFER_ACCEPTED,
    STATUS_OFFER_DECLINED,
    STATUS_OFFER_ISSUED,
    STATUS_PAYMENT_PENDING,
    STATUS_PAYMENT_VERIFIED,
    STATUS_RECEIVED,
    STATUS_REGISTRATION_PENDING,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    STATUS_TRANSFERRED,
    STATUS_TRANSITIONS,
    STATUS_WAITLISTED,
    STATUS_WITHDRAWN,
    STATUS_COMPLETED,
    STATUS_ASSESSMENT_SCHEDULED,
    STATUS_INTERVIEW_SCHEDULED,
    STATUS_UNDER_REVIEW,
    AdmissionApplication,
    AdmissionApplicationEvent,
    AdmissionDocument,
    AdmissionFieldMapping,
    AdmissionFormConnection,
    AdmissionOffer,
    AdmissionSettings,
    AdmissionSubmission,
    SOURCE_STUDENT_REGISTER,
)

# ---------------------------------------------------------------------------
# Fields a Google Form answer may be mapped onto
# ---------------------------------------------------------------------------
FIELD_TARGETS = [
    ("full_name", "Student full name"),
    ("first_name", "Student first name (combined with last name)"),
    ("last_name", "Student last name"),
    ("gender", "Gender"),
    ("date_of_birth", "Date of birth"),
    ("requested_class", "Requested class / grade"),
    ("requested_stream", "Requested stream"),
    ("academic_year", "Academic year"),
    ("previous_school", "Previous school"),
    ("student_type", "Day / boarding"),
    ("parent_name", "Parent / guardian name"),
    ("parent_relationship", "Parent relationship"),
    ("parent_email", "Parent email"),
    ("parent_phone", "Parent phone"),
    ("address", "Home address"),
    ("category", "Application category"),
    ("notes", "Additional comments (application notes)"),
    ("medical_notes", "Medical / health information (restricted)"),
]
FIELD_TARGET_LABELS = dict(FIELD_TARGETS)
#: Never copied into Student profile fields; held on the application only.
RESTRICTED_TARGETS = {"medical_notes"}
DEFAULT_REQUIRED_FIELDS = ["full_name"]

#: Common Google Forms question wordings, used to suggest a mapping.
FIELD_ALIASES = {
    "full_name": ["child's full name", "childs full name", "student full name",
                  "learner full name", "learner's name", "student name",
                  "child name", "full name", "name of applicant",
                  "applicant name", "name of learner", "name of child",
                  "child's name", "pupil name"],
    "first_name": ["first name", "student first name", "child's first name"],
    "last_name": ["last name", "surname", "student last name", "family name"],
    "gender": ["gender", "sex", "student gender", "child's gender"],
    "date_of_birth": ["date of birth", "dob", "birth date", "date of birth (dd/mm/yyyy)",
                      "student date of birth", "child's date of birth"],
    "requested_class": ["applying for class", "class applying for", "grade applying for",
                        "requested class", "class", "grade", "year group",
                        "which class", "class of entry", "preferred class"],
    "requested_stream": ["stream", "preferred stream", "requested stream",
                         "stream applying for"],
    "academic_year": ["academic year", "year of admission", "entry year",
                      "academic year applying for", "session"],
    "previous_school": ["previous school", "former school", "last school attended",
                        "current school", "school attended"],
    "student_type": ["day or boarding", "boarding status", "student type",
                     "day scholar or boarder", "boarding preference"],
    "parent_name": ["parent's name", "parent name", "guardian name",
                    "parent/guardian name", "name of parent", "father's name",
                    "mother's name", "parent or guardian"],
    "parent_relationship": ["relationship", "relationship to child",
                            "relationship to student", "parent relationship"],
    "parent_email": ["parent email", "parent's email", "guardian email",
                     "email address", "email", "parent email address"],
    "parent_phone": ["parent phone", "parent's phone", "phone number",
                     "telephone", "contact number", "guardian phone",
                     "mobile number", "parent phone number"],
    "address": ["address", "home address", "residential address", "physical address"],
    "category": ["application category", "category", "admission category",
                 "type of application"],
    "notes": ["additional comments", "comments", "any other information",
              "other information", "remarks", "additional information"],
    "medical_notes": ["medical information", "medical conditions", "health information",
                      "allergies", "special medical needs", "medical notes"],
}


class IntegrationError(Exception):
    """A rejected Google Forms request, carrying the HTTP status to return."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class LifecycleError(Exception):
    """A lifecycle action the school's own rules do not allow yet."""


# ---------------------------------------------------------------------------
# Connection secrets
# ---------------------------------------------------------------------------
def _fernet():
    from cryptography.fernet import Fernet

    digest = hashlib.sha256(
        (str(django_settings.SECRET_KEY) + "|edudata-admissions-v1").encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def generate_secret():
    return "edu_" + secrets.token_urlsafe(32)


def encrypt_secret(raw):
    return _fernet().encrypt(raw.encode()).decode()


def decrypt_secret(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:  # wrong key / corrupted token — never leak details
        return ""


def connection_secret(connection):
    """The raw signing secret, decrypted for signature verification only."""
    return decrypt_secret(connection.secret_token)


def rotate_secret(connection):
    raw = generate_secret()
    connection.secret_token = encrypt_secret(raw)
    connection.secret_hint = raw[:6] + "…" + raw[-4:]
    connection.last_secret_rotated_at = timezone.now()
    connection.save(update_fields=[
        "secret_token", "secret_hint", "last_secret_rotated_at", "updated_at"])
    return raw


# ---------------------------------------------------------------------------
# Google Form helpers
# ---------------------------------------------------------------------------
_FORM_ID_RE = re.compile(
    r"docs\.google\.com/forms/(?:d/e/|d/)([A-Za-z0-9_-]{10,})")


def parse_form_url(url):
    """Return the Google Form id from a view/edit URL, or ``""``."""
    match = _FORM_ID_RE.search(url or "")
    if match:
        return match.group(1)
    return ""


def form_view_url(form_id):
    return f"https://docs.google.com/forms/d/e/{form_id}/viewform"


#: Blocks that are not questions: title/description, image, section header.
_NON_QUESTION_BLOCKS = {6, 7, 8}


def fetch_form_questions(form_id, timeout=8):
    """Return ``(titles, form_title, error)`` for a published Google Form.

    The public form page embeds its own question list, so the mapping screen can
    be filled in before the first submission has arrived. Private or unpublished
    forms expose nothing; the caller then asks the admin to paste the titles.
    """
    if not form_id:
        return [], "", "This connection has no Google Form id yet."
    request = urllib.request.Request(
        form_view_url(form_id),
        headers={"User-Agent": "Mozilla/5.0 (compatible; EduDataHub/1.0)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            page = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError):
        return [], "", ("Google did not return this form. Check that the form is "
                        "published and that the connection uses its live link, "
                        "then paste the question titles below.")
    match = re.search(r"FB_PUBLIC_LOAD_DATA_ = (.*?);</script>", page, re.S)
    if not match:
        return [], "", ("Google returned the form without its question list — it "
                        "is probably not public. Paste the question titles below.")
    try:
        data = json.loads(match.group(1))
        items = data[1][1] or []
    except (ValueError, IndexError, TypeError):
        return [], "", ("The form's question list could not be read. Paste the "
                        "question titles below.")
    titles = []
    for item in items:
        if not isinstance(item, list) or len(item) < 4:
            continue
        title = str(item[1] or "").strip()
        if not title or item[3] in _NON_QUESTION_BLOCKS:
            continue
        titles.append(title)
    try:
        form_title = str(data[1][8] or "").strip() if len(data[1]) > 8 else ""
    except (IndexError, TypeError):
        form_title = ""
    if not titles:
        return [], form_title, ("This Google Form has no questions yet. Add the "
                                "questions in Google Forms, then load them again.")
    return list(dict.fromkeys(titles)), form_title, ""


# ---------------------------------------------------------------------------
# Pulling responses from the Google Form response sheet
# ---------------------------------------------------------------------------
# Apps Script can only *push* to a server Google's servers can reach. A private
# preview link refuses Google, so the app also reads the response sheet itself
# through Google's CSV view of a link-shared spreadsheet.
_SHEET_ID_RE = re.compile(r"docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})")

#: Sheet columns Google adds itself. A row holding only these has no answers.
_SHEET_SYSTEM_COLUMNS = {"Timestamp", "Submitted At", "Submission Time"}


def parse_sheet_id(value):
    """Return the spreadsheet id from a Sheets URL, or a bare id."""
    text = (value or "").strip()
    match = _SHEET_ID_RE.search(text)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{25,}", text):
        return text
    return ""


def parse_sheet_gid(value):
    """Return the tab (gid) in a Sheets URL, or ``""`` for the first tab."""
    match = re.search(r"[?&#]gid=(\d+)", value or "")
    return match.group(1) if match else ""


def sheet_csv_url(connection):
    sheet_id = parse_sheet_id(connection.spreadsheet_id or connection.spreadsheet_url)
    if not sheet_id:
        return ""
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv"
    gid = parse_sheet_gid(connection.spreadsheet_url)
    if gid:
        url += f"&gid={gid}"
    return url


def fetch_sheet_rows(connection, timeout=20):
    """Return ``(headers, rows, error)`` read from the response spreadsheet.

    The spreadsheet has to be shared as *Anyone with the link → Viewer*: a
    private preview cannot be reached from Google, so the school app pulls the
    answers instead of waiting for a delivery that can never arrive.
    """
    url = sheet_csv_url(connection)
    if not url:
        return [], [], ("Add the Google Form response spreadsheet link first — "
                        "open the response sheet and copy its address bar.")
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; EduDataHub/1.0)"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return [], [], ("Google refused to share the sheet. In the spreadsheet "
                            "choose Share → Anyone with the link → Viewer, then "
                            "pull again.")
        if exc.code == 404:
            return [], [], ("That spreadsheet was not found. Check the response "
                            "sheet link and try again.")
        return [], [], f"Google returned HTTP {exc.code} for the response sheet."
    except (urllib.error.URLError, OSError, ValueError):
        return [], [], ("Google did not return the response sheet. Check the link "
                        "and the sheet's sharing settings, then pull again.")
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    rows = [row for row in reader if any((cell or "").strip() for cell in row)]
    if not rows:
        return [], [], ("The response sheet is empty. Submit a test response, or "
                        "check that the link points at the Answers tab.")
    return [cell.strip() for cell in rows[0]], rows[1:], ""


def _unique_titles(titles):
    """Make sheet headers safe as answer keys (no blanks, no collisions)."""
    unique, seen = [], {}
    for index, title in enumerate(titles, start=1):
        title = (title or "").strip() or f"Column {index}"
        if title in seen:
            seen[title] += 1
            title = f"{title} ({seen[title]})"
        else:
            seen[title] = 1
        unique.append(title)
    return unique


def sync_connection_from_sheet(connection, row_limit=500):
    """File every answer row of the response sheet as a submission.

    Row ids are stable (``sheet-<spreadsheet>-<row>``), so pulling the same
    sheet twice skips rows that were already filed instead of duplicating them.
    Returns ``{"sent", "skipped", "failed", "errors", "rows"}``.
    """
    headers, rows, error = fetch_sheet_rows(connection)
    if error:
        raise IntegrationError(error)
    headers = _unique_titles(headers)
    if len(headers) < 2:
        raise IntegrationError(
            "The response sheet has no answer columns yet. Submit a response "
            "first, then pull again.")

    sheet_key = parse_sheet_id(
        connection.spreadsheet_id or connection.spreadsheet_url) or "sheet"
    result = {"sent": 0, "skipped": 0, "failed": 0, "closed": 0,
              "errors": [], "rows": min(len(rows), row_limit)}
    for index, row in enumerate(rows[:row_limit], start=2):
        answers = {}
        for title, value in zip(headers, row):
            value = (value or "").strip()
            if title and value:
                answers[title] = value
        if not answers or set(answers) <= _SHEET_SYSTEM_COLUMNS:
            result["skipped"] += 1
            continue
        payload = {
            "form_id": connection.form_id,
            "response_id": f"sheet-{sheet_key}-{index}",
            "answers": answers,
            "sheet_row": index,
        }
        try:
            submission, state = ingest_submission(
                connection, payload, source_ip="sheet-sync")
        except IntegrityError:
            # Two workers pulled the same row at once: the unique response id
            # already recorded it, so this row is simply already filed.
            result["skipped"] += 1
            continue
        except IntegrationError as exc:
            result["failed"] += 1
            result["errors"].append(f"Row {index}: {exc}")
            continue
        if state in ("processed", "reconciled"):
            result["sent"] += 1
        elif state == "duplicate":
            result["skipped"] += 1
        elif state == "ignored":
            # Recorded while applications were closed; never filed later.
            result["closed"] += 1
        else:
            result["failed"] += 1
            result["errors"].append(
                f"Row {index}: {submission.error or 'could not be filed'}")

    connection.last_synced_at = timezone.now()
    connection.save(update_fields=["last_synced_at", "updated_at"])
    return result


def endpoint_path(connection):
    return f"/admissions/integrations/google-forms/{connection.pk}/"


def apps_script_template(connection, secret, endpoint):
    """A ready-to-paste Apps Script bound to the form's response sheet."""
    form_id = connection.form_id or ""
    payload = {
        "form_id": form_id,
        "spreadsheet_id": connection.spreadsheet_id or "",
        "connection": connection.pk,
    }
    return """
/**
 * EduData Hub — Google Forms admission bridge
 * Form: %(name)s
 *
 * INSTALL (one time, per form):
 *  1. Open the Google Form, then Responses -> Link to Sheets.
 *  2. In that response spreadsheet: Extensions -> Apps Script.
 *  3. Replace Code.gs with this whole file, then Save.
 *  4. Run installTrigger() once and approve the authorisation prompt.
 *  5. Responses that arrived before the trigger existed: run
 *     sendExistingResponses() once and read the log — every delivery
 *     prints the HTTP status the server replied with.
 *
 * The script works entirely from the response spreadsheet: it needs no
 * permission to open the form itself, so installTrigger() cannot fail with
 * "No item with the given ID could be found".
 *
 * Do not share this file: it contains this form's signing secret.
 */
var EDUDATA_ENDPOINT = %(endpoint)s;
var EDUDATA_SECRET   = %(secret)s;
var EDUDATA_FORM_ID  = %(form_id)s;

function installTrigger() {
  var sheet = SpreadsheetApp.getActiveSpreadsheet();
  if (!sheet) {
    throw new Error(
        'Open the Google Form response spreadsheet (Responses -> Link to ' +
        'Sheets), then run installTrigger() from there.');
  }
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'onFormSubmit') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('onFormSubmit')
      .forSpreadsheet(sheet)
      .onFormSubmit()
      .create();
  Logger.log('EduData Hub trigger installed on spreadsheet "' +
      sheet.getName() + '". Every new response is now sent automatically.');
}

/* Send every response already sitting in the sheet, oldest first. Use this
   after installing the trigger so nothing submitted earlier is lost. */
function sendExistingResponses() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  if (!ss) {
    throw new Error('Open the Google Form response spreadsheet first.');
  }
  var sheet = ss.getSheets()[0];
  var values = sheet.getDataRange().getValues();
  if (values.length < 2) {
    Logger.log('The response sheet is empty — nothing to send yet.');
    return;
  }
  var headers = values[0];
  var sent = 0;
  var failed = 0;
  for (var r = 1; r < values.length; r++) {
    var row = values[r];
    var answers = {};
    var hasAnswer = false;
    for (var c = 0; c < headers.length; c++) {
      if (!headers[c]) continue;
      var value = row[c] === null || row[c] === undefined ? '' : String(row[c]);
      answers[String(headers[c])] = value;
      if (value) hasAnswer = true;
    }
    if (!hasAnswer) continue;
    var code = edudataSend_(answers, 'sheet-' + sheet.getSheetId() + '-' + (r + 1));
    if (code === 200) { sent++; } else { failed++; }
    Utilities.sleep(300);
  }
  Logger.log('Finished: ' + sent + ' sent, ' + failed + ' failed. ' +
      'Each status line above shows what the server replied.');
}

/* Installed trigger target: works for spreadsheet "on form submit" events
   (namedValues/values) and for form events (response). */
function onFormSubmit(e) {
  var answers = edudataAnswers_(e);
  if (!answers) {
    Logger.log('No answers in this event; nothing sent.');
    return;
  }
  var responseId = '';
  try {
    if (e && e.response) responseId = e.response.getId();
  } catch (err) {
    responseId = '';
  }
  if (!responseId && e && e.range) {
    responseId = 'sheet-' + e.range.getSheet().getSheetId() + '-' + e.range.getRow();
  }
  edudataSend_(answers, responseId);
}

function edudataAnswers_(e) {
  var answers = {};
  if (!e) return null;
  if (e.namedValues) {
    Object.keys(e.namedValues).forEach(function (k) {
      var v = e.namedValues[k];
      answers[k] = (v instanceof Array) ? v.join(', ') : v;
    });
    return answers;
  }
  if (e.response) {
    e.response.getItemResponses().forEach(function (item) {
      answers[item.getItem().getTitle()] = item.getResponse();
    });
    return answers;
  }
  if (e.values && e.range) {
    var headers = e.range.getSheet()
        .getRange(1, 1, 1, e.values.length).getValues()[0];
    headers.forEach(function (header, i) { answers[header] = e.values[i]; });
    return answers;
  }
  return null;
}

function edudataSend_(answers, responseId) {
  var body = JSON.stringify({
    form_id: EDUDATA_FORM_ID,
    response_id: responseId || '',
    submitted_at: new Date().toISOString(),
    answers: answers
  });
  var timestamp = Math.floor(Date.now() / 1000).toString();
  var signature = Utilities.computeHmacSha256Signature(
      timestamp + '.' + body, EDUDATA_SECRET);
  signature = signature.map(function (b) {
    var v = (b < 0 ? b + 256 : b).toString(16);
    return v.length === 1 ? '0' + v : v;
  }).join('');

  var code = 0;
  try {
    var res = UrlFetchApp.fetch(EDUDATA_ENDPOINT, {
      method: 'post',
      contentType: 'application/json',
      payload: body,
      muteHttpExceptions: true,
      headers: {
        'X-EduData-Timestamp': timestamp,
        'X-EduData-Signature': signature
      }
    });
    code = res.getResponseCode();
    Logger.log(code + ' ' + (responseId || '(no id)') + ' ' + res.getContentText());
  } catch (err) {
    Logger.log('Delivery failed: ' + err);
  }
  return code;
}
""" % {
        "name": connection.name.replace("*/", ""),
        "endpoint": json.dumps(endpoint),
        "secret": json.dumps(secret),
        "form_id": json.dumps(form_id),
    }


def normalize_question(text):
    text = (text or "").lower().strip()
    text = text.replace("’", "'")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def suggest_field(question_title):
    """Best-effort target field for a question title (suggestion only)."""
    key = normalize_question(question_title)
    if not key:
        return ""
    for target, aliases in FIELD_ALIASES.items():
        if key in aliases:
            return target
    for target, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            if alias in key or key in alias:
                return target
    return ""


def suggestions_for(connection, question_titles):
    """Rows for the mapping screen: existing mapping or a suggested target."""
    existing = {m.question_title: m for m in connection.mappings.all()}
    rows = []
    for title in question_titles:
        mapping = existing.get(title)
        rows.append({
            "title": title,
            "target": mapping.target_field if mapping else suggest_field(title),
            "required": mapping.is_required if mapping else False,
            "mapped": bool(mapping),
        })
    # Keep questions already mapped even if this sample did not include them.
    seen = set(question_titles)
    for title, mapping in existing.items():
        if title not in seen:
            rows.append({"title": title, "target": mapping.target_field,
                         "required": mapping.is_required, "mapped": True})
    return rows


def normalize_answers(payload):
    """Accept the bridge payload shapes and return ``{question: value}``."""
    answers = payload.get("answers") if isinstance(payload, dict) else None
    if answers is None and isinstance(payload, dict):
        answers = payload.get("responses")
    if isinstance(answers, dict):
        return {str(k): v for k, v in answers.items() if str(k).strip()}
    if isinstance(answers, list):
        out = {}
        for row in answers:
            if not isinstance(row, dict):
                continue
            title = row.get("title") or row.get("question") or row.get("name")
            if title:
                out[str(title)] = row.get("value", row.get("answer", ""))
        return out
    return {}


# ---------------------------------------------------------------------------
# Webhook verification
# ---------------------------------------------------------------------------
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_TIMESTAMP_SKEW = 300  # seconds
MAX_SUBMISSIONS_PER_MINUTE = 120


def verify_webhook(connection, body, timestamp, signature, require_active=True):
    """Authenticate one delivery. Raises :class:`IntegrationError` on failure.

    ``require_active=False`` exists for the admin "Test connection" self-test,
    which the setup flow runs *before* activation and which only needs to prove
    that the stored secret signs and verifies. Real deliveries keep the
    default gate: an inactive connection accepts nothing.
    """
    if require_active and connection.status != "active":
        raise IntegrationError("This connection is not active.", 403)
    secret = connection_secret(connection)
    if not secret:
        raise IntegrationError("This connection has no signing secret.", 403)
    if len(body) > MAX_PAYLOAD_BYTES:
        raise IntegrationError("Payload too large.", 413)
    if not timestamp or not signature:
        raise IntegrationError("Missing signature headers.", 401)
    try:
        ts = int(str(timestamp).strip())
    except (TypeError, ValueError):
        raise IntegrationError("Invalid timestamp.", 401)
    now = int(timezone.now().timestamp())
    if abs(now - ts) > MAX_TIMESTAMP_SKEW:
        raise IntegrationError("Timestamp outside the allowed window.", 401)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise IntegrationError("Body must be UTF-8 JSON.", 400)
    expected = hmac.new(
        secret.encode(), f"{ts}.{text}".encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, str(signature).strip().lower()):
        raise IntegrationError("Invalid signature.", 401)
    recent = AdmissionSubmission.objects.filter(
        connection=connection,
        received_at__gte=timezone.now() - timedelta(minutes=1),
    ).count()
    if recent >= MAX_SUBMISSIONS_PER_MINUTE:
        raise IntegrationError("Too many submissions for this connection.", 429)
    return ts


# ---------------------------------------------------------------------------
# Value coercion
# ---------------------------------------------------------------------------
_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d",
                 "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y")


def coerce_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    parsed = parse_date(text)
    if parsed:
        return parsed
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def coerce_gender(value):
    text = normalize_question(str(value or ""))
    if text in {"male", "m", "boy", "1"} or text.startswith("male"):
        return "Male"
    if text in {"female", "f", "girl", "2"} or text.startswith("female"):
        return "Female"
    return ""


def coerce_student_type(value):
    text = normalize_question(str(value or ""))
    if "week" in text:
        return "Weekly Boarding"
    if "board" in text or "hostel" in text:
        return "Boarding"
    if "day" in text:
        return "Day Scholar"
    return ""


def coerce_decimal(value):
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return Decimal("0.00")


def _match_named(value, queryset):
    """Resolve a class/stream name from a free-text answer."""
    text = str(value or "").strip()
    if not text:
        return None
    found = queryset.filter(name__iexact=text).first()
    if found:
        return found
    found = queryset.filter(name__istartswith=text).first()
    if found:
        return found
    numbers = re.findall(r"\d+", text)
    if numbers:
        for row in queryset:
            if re.findall(r"\d+", row.name) == numbers:
                return row
    return None


def apply_answers(connection, answers):
    """Map raw form answers onto application fields.

    Returns ``(data, errors)``. Values for restricted targets are placed in
    ``data["medical_notes"]`` only — never in a Student profile field.
    """
    from results.models import AcademicYear, SchoolClass, Stream

    normalized = {normalize_question(k): v for k, v in answers.items()}
    raw_by_title = {str(k): v for k, v in answers.items()}
    data = {}
    errors = []

    mappings = list(connection.mappings.all())
    used_targets = set()
    school = connection.school
    classes = SchoolClass.objects.filter(school=school)
    streams = Stream.objects.filter(school=school)

    for mapping in mappings:
        raw = None
        if mapping.question_title in raw_by_title:
            raw = raw_by_title[mapping.question_title]
        else:
            raw = normalized.get(normalize_question(mapping.question_title))
        if isinstance(raw, list):
            raw = ", ".join(str(v) for v in raw if v not in (None, ""))
        raw = "" if raw is None else str(raw).strip()
        target = mapping.target_field
        if not raw:
            if mapping.is_required:
                errors.append(f"“{mapping.question_title}” is required.")
            continue
        used_targets.add(target)

        if target in ("requested_class", "requested_stream"):
            row = _match_named(raw, classes if target == "requested_class" else streams)
            if row is None:
                if mapping.is_required:
                    label = "class" if target == "requested_class" else "stream"
                    errors.append(
                        f"“{raw}” does not match any {label} configured for this school.")
                continue
            data[target] = row
        elif target == "academic_year":
            year = AcademicYear.objects.filter(school=school, name__iexact=raw).first()
            if year is None and re.fullmatch(r"\d{4}", raw):
                year = AcademicYear.objects.filter(school=school, name=raw).first()
            if year is None:
                if mapping.is_required:
                    errors.append(
                        f"“{raw}” does not match an academic year for this school.")
                continue
            data[target] = year
        elif target == "date_of_birth":
            parsed = coerce_date(raw)
            if parsed is None:
                errors.append(f"“{mapping.question_title}” is not a valid date.")
                continue
            data[target] = parsed
        elif target == "gender":
            gender = coerce_gender(raw)
            if not gender:
                errors.append(f"“{mapping.question_title}” must be Male or Female.")
                continue
            data[target] = gender
        elif target == "student_type":
            data[target] = coerce_student_type(raw) or ""
        elif target == "parent_email":
            if "@" not in raw:
                errors.append(f"“{mapping.question_title}” is not a valid email address.")
                continue
            data[target] = raw
        else:
            data[target] = raw

    if not data.get("full_name"):
        first = data.pop("first_name", "")
        last = data.pop("last_name", "")
        combined = " ".join(part for part in (first, last) if part).strip()
        if combined:
            data["full_name"] = combined
    else:
        data.pop("first_name", None)
        data.pop("last_name", None)

    required = set(DEFAULT_REQUIRED_FIELDS) | set(connection.required_fields or [])
    required |= {m.target_field for m in mappings if m.is_required}
    for field in sorted(required):
        if field in ("first_name", "last_name"):
            continue
        if not data.get(field):
            label = FIELD_TARGET_LABELS.get(field, field.replace("_", " "))
            message = f"Missing required field: {label}."
            if message not in errors:
                errors.append(message)
    return data, errors


# ---------------------------------------------------------------------------
# Application creation / reconciliation
# ---------------------------------------------------------------------------
def settings_for(school):
    obj, _ = AdmissionSettings.objects.get_or_create(school=school)
    return obj


def next_reference(school, prefix=None):
    prefix = (prefix or settings_for(school).application_prefix or "APP").strip()
    prefix = re.sub(r"[^A-Za-z0-9]", "", prefix).upper()[:12] or "APP"
    year = timezone.localdate().year
    for _ in range(50):
        count = AdmissionApplication.objects.filter(school=school).count() + 1
        candidate = f"{prefix}-{year}-{count:04d}"
        if not AdmissionApplication.objects.filter(
                school=school, reference=candidate).exists():
            return candidate
    return f"{prefix}-{year}-{uuid.uuid4().hex[:6].upper()}"


def record_event(application, event_type, *, actor=None, from_status="",
                 to_status="", note="", meta=None):
    return AdmissionApplicationEvent.objects.create(
        application=application,
        event_type=event_type,
        from_status=from_status or "",
        to_status=to_status or "",
        note=note or "",
        actor=actor if getattr(actor, "pk", None) else None,
        meta=meta or {},
    )


def status_rank(status):
    """Position of a status in the lifecycle, or -1 when it is unknown."""
    order = [key for key, _label in APPLICATION_STATUSES]
    try:
        return order.index(status)
    except ValueError:
        return -1


def is_skip_forward(old, new):
    """True when ``new`` is a later stage than ``old``."""
    return status_rank(new) > status_rank(old) >= 0


def set_status(application, new_status, *, actor=None, note="", force=False,
               skip=False, event_type="status"):
    """Move an application through the lifecycle, recording history.

    ``skip`` lets staff jump forward over the stages in between, which is
    how a school handles a walk-in or a fast-tracked learner. A backward
    move still follows the transition map.
    """
    if new_status not in dict(APPLICATION_STATUSES):
        raise LifecycleError("Unknown application status.")
    old = application.status
    if old == new_status:
        return application
    if (not force and new_status not in STATUS_TRANSITIONS.get(old, [])
            and not (skip and is_skip_forward(old, new_status))):
        raise LifecycleError(
            f"Cannot move an application from “{STATUS_LABELS.get(old, old)}” "
            f"to “{STATUS_LABELS.get(new_status, new_status)}”. "
            "Complete the earlier stage first, or use a configured exception."
        )
    application.status = new_status
    update = ["status", "updated_at"]
    now = timezone.now()
    if new_status in (STATUS_REJECTED, STATUS_WAITLISTED, STATUS_APPROVED):
        application.decided_at = now
        application.decided_by = actor if getattr(actor, "pk", None) else None
        update += ["decided_at", "decided_by"]
    if new_status in (STATUS_SUBMITTED, STATUS_RECEIVED) and not application.submitted_at:
        application.submitted_at = now
        update.append("submitted_at")
    if note:
        application.decision_reason = note
        update.append("decision_reason")
    application.save(update_fields=list(dict.fromkeys(update)))
    record_event(application, event_type, actor=actor, from_status=old,
                 to_status=new_status, note=note)
    # Keep the register in step: an application that has a learner follows
    # the centre's lifecycle (enrolled / withdrawn / transferred / completed).
    if application.student_id and new_status in {
            STATUS_ENROLLED, STATUS_WITHDRAWN, STATUS_TRANSFERRED, STATUS_COMPLETED}:
        from . import bridge

        bridge.sync_student_from_application(application, actor=actor)
    return application


def _locked_for_update(application):
    return AdmissionApplication.objects.select_for_update().get(pk=application.pk)


def ingest_submission(connection, payload, *, source_ip="", signature=""):
    """Process one authenticated Google Forms delivery.

    Returns ``(submission, state)`` where state is one of ``processed``,
    ``reconciled``, ``duplicate`` or ``failed``.
    """
    if not isinstance(payload, dict):
        raise IntegrationError("Payload must be a JSON object.", 400)
    form_id = str(payload.get("form_id") or payload.get("formId") or "").strip()
    if connection.form_id and form_id and form_id != connection.form_id:
        raise IntegrationError("This submission belongs to a different form.", 400)
    answers = normalize_answers(payload)
    if not answers:
        raise IntegrationError("The submission contains no answers.", 400)
    response_id = str(
        payload.get("response_id") or payload.get("responseId") or "").strip()[:200]
    payload_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    fingerprint = hashlib.sha256(str(signature).encode()).hexdigest()[:16]

    now = timezone.now()
    connection.last_synced_at = now
    connection.last_submission_at = now
    connection.save(update_fields=["last_synced_at", "last_submission_at", "updated_at"])

    # --- duplicate by Google response id -----------------------------------
    if response_id:
        existing = connection.submissions.filter(
            google_response_id=response_id).first()
        if existing:
            existing.attempts += 1
            existing.save(update_fields=["attempts"])
            return existing, "duplicate"
    # --- duplicate by identical payload already processed ------------------
    previous = connection.submissions.filter(
        payload_hash=payload_hash,
        status__in=["processed", "reconciled"],
    ).first()
    if previous:
        sub = AdmissionSubmission.objects.create(
            connection=connection, school=connection.school,
            google_response_id="", payload=payload, payload_hash=payload_hash,
            status="duplicate", application=previous.application,
            signature_fingerprint=fingerprint, source_ip=source_ip or "",
            processed_at=timezone.now(),
        )
        return sub, "duplicate"

    # --- application window ------------------------------------------------
    # A closed form is not deleted and needs no reconnection: responses that
    # arrive while it is closed are recorded as ignored so they are traceable
    # and are never filed later when the school reopens applications.
    if not connection.is_accepting_applications:
        note = connection.applications_window_note or "Applications are closed."
        submission = AdmissionSubmission.objects.create(
            connection=connection, school=connection.school,
            google_response_id=response_id, payload=payload,
            payload_hash=payload_hash, status="ignored",
            error=f"Applications are closed — response not accepted. {note}",
            signature_fingerprint=fingerprint,
            source_ip=(source_ip or "")[:64],
            processed_at=timezone.now(),
        )
        return submission, "ignored"

    submission = AdmissionSubmission.objects.create(
        connection=connection, school=connection.school,
        google_response_id=response_id, payload=payload, payload_hash=payload_hash,
        status="received", signature_fingerprint=fingerprint,
        source_ip=(source_ip or "")[:64],
    )

    data, errors = apply_answers(connection, answers)
    if errors:
        submission.status = "failed"
        submission.error = " ".join(errors)
        submission.processed_at = timezone.now()
        submission.save(update_fields=["status", "error", "processed_at"])
        connection.status = "error"
        connection.last_error = submission.error
        connection.last_error_at = timezone.now()
        connection.save(update_fields=["status", "last_error", "last_error_at", "updated_at"])
        return submission, "failed"

    restricted = {k: data.pop(k) for k in list(data) if k in RESTRICTED_TARGETS}
    try:
        with transaction.atomic():
            app = _reconcile_or_create(connection, data, restricted, answers,
                                       payload, response_id)
            submission.application = app
            reconciled = bool(getattr(app, "_reconciled", False))
            submission.status = "reconciled" if reconciled else "processed"
            submission.processed_at = timezone.now()
            submission.save(update_fields=["application", "status", "processed_at"])
            connection.status = "active"
            connection.last_success_at = timezone.now()
            connection.last_error = ""
            connection.last_error_at = None
            connection.save(update_fields=[
                "status", "last_success_at", "last_error", "last_error_at", "updated_at"])
    except LifecycleError as exc:
        submission.status = "failed"
        submission.error = str(exc)
        submission.processed_at = timezone.now()
        submission.save(update_fields=["status", "error", "processed_at"])
        connection.status = "error"
        connection.last_error = str(exc)
        connection.last_error_at = timezone.now()
        connection.save(update_fields=[
            "status", "last_error", "last_error_at", "updated_at"])
        return submission, "failed"
    return submission, submission.status


def _reconcile_or_create(connection, data, restricted, answers, payload, response_id):
    """Create a new application, or safely reconcile a repeat submission."""
    school = connection.school
    dob = data.get("date_of_birth")
    candidates = AdmissionApplication.objects.select_for_update().filter(
        school=school,
        full_name__iexact=data.get("full_name", ""),
        source=SOURCE_GOOGLE_FORMS,
    )
    if dob:
        candidates = candidates.filter(date_of_birth=dob)
    elif data.get("parent_email"):
        candidates = candidates.filter(parent_email__iexact=data["parent_email"])
    existing = candidates.order_by("-created_at").first()

    fields = {
        "gender": data.get("gender", ""),
        "date_of_birth": dob,
        "previous_school": data.get("previous_school", ""),
        "student_type": data.get("student_type", ""),
        "parent_name": data.get("parent_name", ""),
        "parent_relationship": data.get("parent_relationship", ""),
        "parent_email": data.get("parent_email", ""),
        "parent_phone": data.get("parent_phone", ""),
        "address": data.get("address", ""),
        "notes": data.get("notes", ""),
        "medical_notes": restricted.get("medical_notes", ""),
    }
    if data.get("category"):
        fields["category"] = data["category"]
    if data.get("requested_class"):
        fields["target_class"] = data["requested_class"]
    if data.get("requested_stream"):
        fields["target_stream"] = data["requested_stream"]
    if data.get("academic_year"):
        fields["academic_year"] = data["academic_year"]

    if existing:
        if existing.status in LOCKED_STATUSES:
            raise LifecycleError(
                f"{existing.reference} is already at “{existing.status_label}”. "
                "A late Google Forms update was not applied automatically — "
                "review it and update the application manually if needed.")
        previous = {key: str(getattr(existing, field)) for field, key in (
            ("full_name", "full_name"), ("parent_email", "parent_email"),
            ("parent_phone", "parent_phone"), ("target_class", "target_class"),
            ("medical_notes", "medical_notes"))}
        changed = {}
        for name, value in fields.items():
            if value not in (None, "") and str(getattr(existing, name)) != str(value):
                changed[name] = {"from": str(getattr(existing, name)), "to": str(value)}
                setattr(existing, name, value)
        existing.submitted_answers = answers
        existing.external_form_id = connection.form_id
        existing.external_response_id = response_id
        existing.save()
        record_event(existing, "reconciled", note=(
            "Repeat Google Forms submission reconciled with the existing "
            "application; previous values were preserved in this event."),
            meta={"changed": changed, "previous": previous,
                  "response_id": response_id})
        existing._reconciled = True
        return existing

    app = AdmissionApplication(
        school=school,
        reference=next_reference(school),
        intake=connection.intake,
        academic_year=data.get("academic_year") or connection.academic_year,
        category=data.get("category") or connection.category,
        source=SOURCE_GOOGLE_FORMS,
        status=STATUS_SUBMITTED,
        full_name=data["full_name"],
        target_class=data.get("requested_class") or connection.target_class,
        target_stream=data.get("requested_stream") or connection.target_stream,
        submitted_answers=answers,
        external_form_id=connection.form_id,
        external_response_id=response_id,
        submitted_at=timezone.now(),
        **fields,
    )
    try:
        app.save()
    except IntegrityError:
        app.reference = next_reference(school)
        app.save()
    record_event(app, "submitted", to_status=STATUS_SUBMITTED,
                 note=f"Received from Google Form “{connection.name}”.",
                 meta={"response_id": response_id, "form_id": connection.form_id})
    return app


# ---------------------------------------------------------------------------
# Offers
# ---------------------------------------------------------------------------
def issue_offer(application, actor=None, *, days=None, conditions="", notes=""):
    settings_obj = settings_for(application.school)
    days = int(days or settings_obj.offer_validity_days or 14)
    now = timezone.now()
    offer, created = AdmissionOffer.objects.get_or_create(
        application=application,
        defaults={
            "reference": f"OFR-{application.reference}",
            "status": "issued",
            "issued_by": actor if getattr(actor, "pk", None) else None,
            "issued_at": now,
            "expires_at": now + timedelta(days=days),
            "conditions": conditions,
            "letter_notes": notes,
            "last_sent_at": now,
        },
    )
    if not created:
        offer.status = "issued"
        offer.issued_at = now
        offer.expires_at = now + timedelta(days=days)
        offer.accepted_at = None
        offer.declined_at = None
        offer.withdrawn_at = None
        offer.last_sent_at = now
        offer.conditions = conditions or offer.conditions
        offer.letter_notes = notes or offer.letter_notes
        offer.save()
    if application.status != STATUS_OFFER_ISSUED:
        set_status(application, STATUS_OFFER_ISSUED, actor=actor,
                   note=notes or "Offer issued.", event_type="offer_issued")
    else:
        record_event(application, "offer_reissued", actor=actor,
                     note="Offer re-issued with a new acceptance deadline.")
    return offer


def respond_to_offer(offer, action, actor=None, note=""):
    application = offer.application
    now = timezone.now()
    if action == "accept":
        offer.status = "accepted"
        offer.accepted_at = now
        offer.save(update_fields=["status", "accepted_at"])
        set_status(application, STATUS_OFFER_ACCEPTED, actor=actor,
                   note=note or "Applicant accepted the offer.", event_type="offer_accepted")
    elif action == "decline":
        offer.status = "declined"
        offer.declined_at = now
        offer.save(update_fields=["status", "declined_at"])
        set_status(application, STATUS_OFFER_DECLINED, actor=actor,
                   note=note or "Applicant declined the offer.", event_type="offer_declined")
    elif action == "withdraw":
        offer.status = "withdrawn"
        offer.withdrawn_at = now
        offer.save(update_fields=["status", "withdrawn_at"])
        record_event(application, "offer_withdrawn", actor=actor, note=note)
    elif action == "expire":
        offer.status = "expired"
        offer.save(update_fields=["status"])
        record_event(application, "offer_expired", actor=actor, note=note)
    elif action == "resend":
        offer.last_sent_at = now
        offer.save(update_fields=["last_sent_at"])
        record_event(application, "offer_resent", actor=actor, note=note)
    else:
        raise LifecycleError("Unknown offer action.")
    return offer


# ---------------------------------------------------------------------------
# Enrolment
# ---------------------------------------------------------------------------
STUDENT_ENROLMENT_STATES = {"active", "graduated", "transferred", "withdrawn"}


def set_student_state(student, state, *, actor=None, note="", application=None):
    """Keep ``results.Student`` in step with an admissions lifecycle action.

    The centre's Re-enrolment, Transfers and Graduated sections act on
    applications; this writes the same outcome onto the learner's register
    record so the register shows it (status badge, counts and filter) and the
    change is audit-logged. Returns the student unchanged when the state is
    already correct.
    """
    from results.models import AuditLog

    if state not in STUDENT_ENROLMENT_STATES:
        raise LifecycleError("Unknown enrolment state.")
    previous = student.enrolment_state
    if previous == state and not note:
        return student
    student.enrolment_state = state
    student.enrolment_state_changed_at = timezone.now()
    student.enrolment_state_note = (note or "")[:255]
    if getattr(actor, "pk", None):
        student.modified_by = actor
    student.save(update_fields=[
        "enrolment_state", "enrolment_state_changed_at",
        "enrolment_state_note", "modified_by",
    ])
    try:
        AuditLog.objects.create(
            user=actor if getattr(actor, "pk", None) else None,
            school=student.school,
            action=f"Student marked {student.get_enrolment_state_display().lower()}",
            action_type="update",
            action_details=(f"{student.name} ({student.student_id}): "
                            f"{previous or 'active'} → {state}. {note}").strip(),
            model_name="Student",
            object_id=str(student.pk),
            before={"enrolment_state": previous},
            after={"enrolment_state": state},
        )
    except Exception:
        pass
    if application is not None:
        record_event(
            application, f"student_{state}", actor=actor,
            note=note or f"Student register updated: {state}.",
            meta={"student_id": student.pk, "state": state},
        )
    # The register is also a view of the learner's admissions record: an
    # enrolled application's status follows the register's lifecycle.
    try:
        from . import bridge

        bridge.sync_application_from_student(student, actor=actor, note=note)
    except Exception:
        pass
    return student


def enrolment_blockers(application, settings_obj=None, documents=None):
    """Everything that must still happen before a learner can be enrolled.

    ``settings_obj`` and ``documents`` let the caller pass values it already
    loaded, so rendering one application does not repeat the same queries.
    """
    from results.models import SchoolClass

    blockers = []
    settings_obj = settings_obj or settings_for(application.school)
    allowed = {STATUS_APPROVED, STATUS_OFFER_ACCEPTED, STATUS_REGISTRATION_PENDING,
               STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFIED}
    if application.status not in allowed and application.status != STATUS_ENROLLED:
        blockers.append(
            "The application must be approved, or its offer accepted, before "
            f"enrolment (currently “{application.status_label}”).")
    offer = getattr(application, "offer_record", None)
    if settings_obj.requires_offer_acceptance and offer and offer.status != "accepted":
        blockers.append("The admission offer has not been accepted.")
    if application.target_class_id is None and SchoolClass.objects.filter(
            school=application.school).exists():
        blockers.append("Choose the class the learner is joining.")
    docs = list(documents if documents is not None
                else application.documents.all())
    if any(doc.status in ("pending", "rejected") for doc in docs):
        blockers.append("Some uploaded documents are still pending verification.")
    requirements = application.school.admission_requirements.filter(
        stage="documents", is_required=True)
    requirements = requirements.filter(
        models_q_category(application.category))
    verified_any = any(doc.status == "verified" for doc in docs)
    for requirement in requirements:
        if not verified_any:
            blockers.append(f"Required document not verified: {requirement.label}.")
            break
    if (settings_obj.requires_payment_before_enrolment
            and (application.registration_fee or 0) > 0
            and application.payment_status != "verified"):
        blockers.append("The registration payment has not been verified.")
    return blockers


def models_q_category(category):
    from django.db.models import Q

    return Q(applies_to_category="") | Q(applies_to_category=category or "")


def _current_term():
    month = timezone.localdate().month
    if month <= 4:
        return "Term 1"
    if month <= 8:
        return "Term 2"
    return "Term 3"


def enrol_application(application, actor=None, *, force=False):
    """Create (or safely link) the Student and mark the application enrolled.

    Reuses ``results.Student``, the school's admission-number format,
    ``results.portal`` account provisioning and the existing Invoice/Fee
    ledger. No duplicate student or financial engine is introduced.
    """
    from results import student_ids
    from results.models import AuditLog, Fee, Invoice, Student
    from results.portal import provision_parent_account, provision_student_account

    blockers = enrolment_blockers(application)
    if blockers and not force:
        raise LifecycleError(" ".join(blockers))

    with transaction.atomic():
        app = _locked_for_update(application)
        if app.student_id:
            return app.student, False
        if not app.full_name.strip():
            raise LifecycleError("The application has no applicant name.")

        student = None
        if app.date_of_birth:
            student = Student.objects.filter(
                school=app.school, name__iexact=app.full_name.strip(),
                date_of_birth=app.date_of_birth).first()
        if student is None:
            try:
                new_id = student_ids.generate_student_id(app.school)
            except student_ids.FormatError as exc:
                raise LifecycleError(str(exc))
            student = Student(
                school=app.school,
                student_id=new_id,
                name=app.full_name.strip(),
                gender=app.gender or "Male",
                date_of_birth=app.date_of_birth,
                student_class=app.target_class,
                parent_name=app.parent_name,
                parent_phone=app.parent_phone,
                father_email=app.parent_email,
                student_type=app.student_type or "Day Scholar",
                modified_by=actor if getattr(actor, "pk", None) else None,
            )
            student.save()
        else:
            # Existing learner (e.g. re-enrolment): only fill blanks.
            changed = False
            for field, value in (("student_class", app.target_class),
                                 ("parent_name", app.parent_name),
                                 ("parent_phone", app.parent_phone)):
                if value and not getattr(student, field):
                    setattr(student, field, value)
                    changed = True
            if changed:
                student.modified_by = actor if getattr(actor, "pk", None) else None
                student.save()

        if student.enrolment_state != "active":
            # Re-enrolled learner returning to the register.
            student.enrolment_state = "active"
            student.enrolment_state_changed_at = timezone.now()
            student.enrolment_state_note = "Enrolled through admissions."
            student.save(update_fields=[
                "enrolment_state", "enrolment_state_changed_at",
                "enrolment_state_note",
            ])

        app.student = student
        notes = []
        try:
            provision_student_account(student)
            notes.append("student portal ready")
        except Exception as exc:  # never block enrolment on a portal failure
            notes.append(f"student portal not provisioned ({exc})")
        if app.parent_phone:
            try:
                provision_parent_account(student, app.parent_phone)
                notes.append("parent portal ready")
            except Exception as exc:
                notes.append(f"parent portal not provisioned ({exc})")

        invoice = None
        fee_amount = app.registration_fee or Decimal("0.00")
        if fee_amount > 0:
            invoice = app.invoice
            if invoice is None:
                prefix = app.school.code or f"S{app.school.pk}"
                number = f"ADM-{prefix}-{app.reference}"
                year_name = str(app.academic_year.name) if app.academic_year else ""
                invoice, _ = Invoice.objects.get_or_create(
                    invoice_number=number,
                    defaults={
                        "school": app.school,
                        "student": student,
                        "term": _current_term(),
                        "academic_year": int(year_name) if year_name.isdigit() else None,
                        "other_fees": fee_amount,
                        "notes": (f"Admission registration fee · {app.reference}"
                                  + (f" · {app.category}" if app.category else "")),
                    },
                )
            if app.payment_status == "verified":
                already = Fee.objects.filter(
                    student=student, invoice=invoice,
                    notes__contains=app.reference).exists()
                if not already:
                    Fee.objects.create(
                        school=app.school, student=student, invoice=invoice,
                        amount=fee_amount, term=invoice.term, category="Fee",
                        payment_method="Bank",
                        transaction_code=app.payment_reference or app.reference,
                        received_by=actor if getattr(actor, "pk", None) else None,
                        notes=f"Admission registration fee · {app.reference}",
                    )

        app.invoice = invoice
        app.enrolled_at = app.enrolled_at or timezone.now()
        app.onboarded_at = app.onboarded_at or timezone.now()
        app.save(update_fields=["student", "invoice", "enrolled_at", "onboarded_at",
                                "updated_at"])
        record_event(app, "enrolled", actor=actor, from_status=application.status,
                     to_status=STATUS_ENROLLED,
                     note="Enrolled into the student register as "
                          f"{student.student_id} ({', '.join(notes)}).",
                     meta={"student_id": student.pk})
        if app.status != STATUS_ENROLLED:
            # A fast-tracked learner can start at any earlier stage, so this
            # move is allowed to skip the stages in between.
            set_status(app, STATUS_ENROLLED, actor=actor, skip=True,
                       note="Student record created from the admission.")
        try:
            AuditLog.objects.create(
                user=actor if getattr(actor, "pk", None) else None,
                school=app.school,
                action="Enrolled applicant",
                action_type="create",
                action_details=(f"Enrolled {student.name} ({student.student_id}) "
                                f"from application {app.reference}"),
                model_name="Student",
                object_id=str(student.pk),
            )
        except Exception:
            pass
    return student, True


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------
def dashboard_stats(school):
    from django.db.models import Count, Q

    qs = AdmissionApplication.objects.filter(school=school)
    # One grouped query for the pipeline and one aggregate for the rest:
    # these numbers are requested on the Centre and on the register tab, so
    # six round trips per page became two.
    status_rows = list(qs.values("status").annotate(
        n=Count("id", distinct=True),
        pending=Count(
            "id", distinct=True,
            filter=Q(assessments__outcome="pending")),
    ))
    by_status = {row["status"]: row["n"] for row in status_rows}
    assessments_pending = sum(row["pending"] for row in status_rows)
    totals = qs.aggregate(
        offers_issued=Count("id", filter=Q(offer_record__isnull=False)),
        offers_accepted=Count("id", filter=Q(offer_record__status="accepted")),
        google_submissions=Count("id", filter=Q(source=SOURCE_GOOGLE_FORMS)),
        native_submissions=Count("id", filter=Q(source=SOURCE_NATIVE)),
        continuing=Count("id", filter=Q(source=SOURCE_STUDENT_REGISTER)),
    )
    total = sum(by_status.values())
    enrolled = by_status.get(STATUS_ENROLLED, 0)
    offers_issued = totals["offers_issued"]
    offers_accepted = totals["offers_accepted"]
    conversion = round((enrolled / total) * 100, 1) if total else 0.0
    return {
        "total": total,
        "enquiries": by_status.get(STATUS_ENQUIRY, 0),
        "applications": total - by_status.get(STATUS_ENQUIRY, 0),
        "awaiting_review": (by_status.get(STATUS_SUBMITTED, 0)
                            + by_status.get(STATUS_RECEIVED, 0)
                            + by_status.get(STATUS_UNDER_REVIEW, 0)),
        "documents_missing": by_status.get(STATUS_DOCUMENTS_REQUIRED, 0),
        "assessments_pending": assessments_pending,
        "offers_issued": offers_issued,
        "offers_accepted": offers_accepted,
        "enrolled": enrolled,
        "waitlisted": by_status.get(STATUS_WAITLISTED, 0),
        "rejected": by_status.get(STATUS_REJECTED, 0),
        "withdrawn": by_status.get(STATUS_WITHDRAWN, 0),
        "google_submissions": totals["google_submissions"],
        "native_submissions": totals["native_submissions"],
        "continuing": totals["continuing"],
        "conversion": conversion,
        "by_status": by_status,
    }
