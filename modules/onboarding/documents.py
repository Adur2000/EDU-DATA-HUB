"""Document catalogue: seeded legal templates, placeholder resolution and PDF.

The template bodies deliberately contain no invented company registration
numbers, certifications, prices, uptime guarantees, subprocessors or hosting
locations. Everything factual is a placeholder resolved from verified records
(``ClientOnboarding``, ``results.School``, ``OnboardingSettings``) and the
generator refuses to emit a document while any placeholder is unresolved.
"""
import io
import re

from django.template import Context, Template
from django.utils import timezone
from django.utils.html import escape

from .models import DOC_TYPES, OnboardingSettings

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

#: Filled by the renderer at generation time (tables, signature evidence,
#: document metadata). They are never client data, so they must not be
#: reported as "missing fields" to the user.
RUNTIME_PLACEHOLDERS = {
    "dpa_schedule_table", "subprocessor_table", "document_title",
    "document_reference", "document_version", "document_hash",
    "authority_confirmed", "signature_method", "signed_at",
    "signature_timezone", "signature_evidence", "document_status",
    "provider_countersignature", "final_execution_date", "signature_audit_table",
}

#: Placeholders offered in the template editor toolbar.
PLACEHOLDER_NAMES = [
    "school_name", "school_trading_name", "school_registration_number",
    "school_address", "school_postal_address", "school_country",
    "school_contact_email", "school_contact_phone", "school_website",
    "school_campuses", "school_representative", "school_representative_title",
    "school_representative_email", "school_code",
    "edudata_hub_legal_name", "edudata_hub_registration_number", "edudata_hub_address",
    "agreement_reference", "agreement_date", "subscription_plan", "selected_modules",
    "subscription_fee", "implementation_fee", "tax_rate", "total_first_invoice",
    "currency", "billing_frequency", "subscription_start_date", "subscription_end_date",
    "student_count", "teacher_count", "admin_count", "governing_law",
    "dispute_resolution_location", "data_hosting_location", "support_email",
    "support_phone", "signature_date", "sla_uptime_target", "sla_support_hours",
    "sla_response_target", "sla_resolution_target", "retention_summary",
]

DOCUMENT_CSS = """
@page { size: A4; margin: 20mm 18mm 22mm 18mm;
        @bottom-center { content: "Page " counter(page) " of " counter(pages);
                         font-size: 8pt; color: #6b7280; } }
body { font-family: Helvetica, Arial, sans-serif; font-size: 9.6pt; color: #111827;
       line-height: 1.5; }
.doc-head { border-bottom: 3px solid #6d28d9; padding-bottom: 10px; margin-bottom: 16px; }
.doc-brand { font-size: 15pt; font-weight: bold; color: #4c1d95; letter-spacing: .3px; }
.doc-brand small { display:block; font-size: 8pt; color:#6b7280; font-weight: normal;
                   letter-spacing: 1.4px; text-transform: uppercase; }
.doc-title { font-size: 16pt; color: #1f2937; margin: 14px 0 2px; }
.doc-ref { font-size: 8.5pt; color: #6b7280; }
.doc-meta { width: 100%; border-collapse: collapse; margin: 12px 0 16px; }
.doc-meta td { padding: 4px 6px; border: 1px solid #e5e7eb; font-size: 8.6pt; }
.doc-meta td.k { background: #f5f3ff; color: #4c1d95; font-weight: bold; width: 28%; }
h2 { font-size: 11.5pt; color: #4c1d95; margin: 16px 0 6px; }
h3 { font-size: 10pt; color: #111827; margin: 12px 0 4px; }
p { margin: 5px 0; text-align: justify; }
ol, ul { margin: 6px 0 6px 18px; }
li { margin: 2px 0; }
table.grid { width: 100%; border-collapse: collapse; margin: 8px 0 12px; }
table.grid th { background: #ede9fe; color: #4c1d95; font-size: 8.4pt; text-align: left;
                padding: 5px; border: 1px solid #ddd6fe; }
table.grid td { border: 1px solid #e5e7eb; padding: 5px; font-size: 8.4pt; vertical-align: top; }
.sig { width: 100%; margin-top: 26px; border-collapse: collapse; }
.sig td { width: 50%; padding: 22px 10px 4px; vertical-align: bottom; font-size: 8.6pt; }
.sig .line { border-top: 1px solid #374151; padding-top: 4px; }
.callout { background: #f5f3ff; border-left: 3px solid #6d28d9; padding: 8px 10px;
           margin: 10px 0; font-size: 8.8pt; }
.foot { margin-top: 26px; border-top: 1px solid #e5e7eb; padding-top: 6px;
        font-size: 7.6pt; color: #6b7280; text-align: center; }
"""


def _money(value, currency="KES"):
    try:
        return f"{currency} {value:,.2f}"
    except (TypeError, ValueError):
        return f"{currency} 0.00"


def build_context(case):
    """Every placeholder the catalogue supports, from verified records."""
    settings_obj = OnboardingSettings.load()
    school = case.school
    ctx = {
        "school_name": case.legal_name,
        "school_trading_name": case.trading_name or case.legal_name,
        "school_registration_number": case.registration_number,
        "school_address": case.physical_address,
        "school_postal_address": case.postal_address,
        "school_country": case.country,
        "school_contact_email": case.contact_email,
        "school_contact_phone": case.contact_phone,
        "school_website": case.website,
        "school_campuses": case.campuses,
        "school_representative": case.representative_name,
        "school_representative_title": case.representative_title,
        "school_representative_email": case.representative_email,
        "edudata_hub_legal_name": settings_obj.legal_name,
        "edudata_hub_registration_number": settings_obj.registration_number,
        "edudata_hub_address": settings_obj.registered_address,
        "agreement_reference": case.reference,
        "agreement_date": timezone.localdate().strftime("%d %B %Y"),
        "subscription_plan": case.plan.name if case.plan else "",
        "selected_modules": ", ".join(case.selected_modules or []),
        "subscription_fee": _money(case.subscription_amount, case.currency),
        "implementation_fee": _money(case.implementation_fee, case.currency),
        "tax_rate": f"{case.tax_rate or 0}%",
        "total_first_invoice": _money(case.total_first_invoice, case.currency),
        "currency": case.currency,
        "billing_frequency": case.get_billing_frequency_display() if hasattr(case, "get_billing_frequency_display") else case.billing_frequency,
        "subscription_start_date": case.start_date.strftime("%d %B %Y") if case.start_date else "",
        "subscription_end_date": case.end_date.strftime("%d %B %Y") if case.end_date else "",
        "student_count": case.student_count,
        "teacher_count": case.teacher_count,
        "admin_count": case.admin_count,
        "governing_law": case.governing_law,
        "dispute_resolution_location": case.dispute_resolution_location,
        "data_hosting_location": case.data_hosting_location or settings_obj.data_hosting_location,
        "support_email": settings_obj.support_email,
        "support_phone": settings_obj.support_phone,
        "signature_date": timezone.localdate().strftime("%d %B %Y"),
        "sla_uptime_target": settings_obj.sla_uptime_target,
        "sla_support_hours": settings_obj.sla_support_hours,
        "sla_response_target": settings_obj.sla_response_target,
        "sla_resolution_target": settings_obj.sla_resolution_target,
        "retention_summary": settings_obj.retention_summary,
        "school_code": getattr(school, "code", "") or "",
    }
    return {k: ("" if v is None else v) for k, v in ctx.items()}


def missing_placeholders(body, context):
    return sorted({m for m in PLACEHOLDER_RE.findall(body or "") if not str(context.get(m) or "").strip()})


def render_body(body, context):
    """Resolve placeholders, leaving a visible marker for anything missing."""
    def _sub(match):
        key = match.group(1)
        value = context.get(key)
        if value is None or str(value).strip() == "":
            return f'<span style="color:#b91c1c;font-weight:bold;">[MISSING: {key}]</span>'
        return escape(str(value))

    return PLACEHOLDER_RE.sub(_sub, body or "")


def document_html(document, case, *, as_pdf=True):
    body = render_body(document.body, build_context(case))
    settings_obj = OnboardingSettings.load()
    brand = escape(settings_obj.legal_name or "EduData Hub")
    generated = timezone.localtime().strftime("%d %B %Y %H:%M")
    meta = f"""
    <table class="doc-meta">
      <tr><td class="k">Document reference</td><td>{escape(document.reference)}</td>
          <td class="k">Version</td><td>v{document.version}</td></tr>
      <tr><td class="k">Client</td><td>{escape(case.legal_name)}</td>
          <td class="k">Agreement reference</td><td>{escape(case.reference)}</td></tr>
      <tr><td class="k">Jurisdiction</td><td>{escape(document.get_jurisdiction_display())}</td>
          <td class="k">Generated</td><td>{generated}</td></tr>
    </table>"""
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <title>{escape(document.title)}</title>
    <style>{DOCUMENT_CSS if as_pdf else ""}</style></head><body>
    <div class="doc-head">
      <div class="doc-brand">{brand}<small>Client Onboarding · EduData Hub</small></div>
    </div>
    <div class="doc-title">{escape(document.title)}</div>
    <div class="doc-ref">{escape(document.reference)} · v{document.version}</div>
    {meta}
    {body}
    <div class="foot">{brand} · {escape(settings_obj.support_email or "")} ·
      {escape(settings_obj.website if hasattr(settings_obj, "website") else "")}
      Document {escape(document.reference)} v{document.version}</div>
    </body></html>"""


def document_pdf_bytes(document, case):
    from xhtml2pdf import pisa

    html = document_html(document, case, as_pdf=True)
    buf = io.BytesIO()
    result = pisa.CreatePDF(html, dest=buf, encoding="utf-8")
    if result.err:
        raise ValueError("PDF generation failed for this document.")
    return buf.getvalue()


def pack_pdf_bytes(case, documents=None):
    """One combined PDF of the whole contract pack (or the executed pack)."""
    from xhtml2pdf import pisa

    documents = list(documents if documents is not None else case.required_docs.order_by("doc_type"))
    parts = []
    for doc in documents:
        parts.append(
            f'<div style="page-break-after: always;">{document_html(doc, case, as_pdf=False)}</div>'
        )
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><style>"
        + DOCUMENT_CSS
        + "</style></head><body>"
        + "".join(parts)
        + "</body></html>"
    )
    buf = io.BytesIO()
    result = pisa.CreatePDF(html, dest=buf, encoding="utf-8")
    if result.err:
        raise ValueError("PDF generation failed for the contract pack.")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Seeded templates
# ---------------------------------------------------------------------------
def _templates():
    """Return the seeded catalogue (Kenya base + international variants)."""
    rows = []

    def add(doc_type, title, body, jurisdiction="kenya", key=None):
        rows.append({
            "doc_type": doc_type,
            "key": key or f"{doc_type}-{jurisdiction}",
            "title": title,
            "jurisdiction": jurisdiction,
            "body": body.strip(),
        })

    add("master_saas", "Master SaaS Subscription & Services Agreement", """
<h2>1. Parties</h2>
<p>This Master SaaS Subscription and Services Agreement ("Agreement") is made between
<b>{{edudata_hub_legal_name}}</b>, registration number {{edudata_hub_registration_number}},
of {{edudata_hub_address}} ("EduData Hub", "Provider", "we") and
<b>{{school_name}}</b>, registration number {{school_registration_number}},
of {{school_address}}, {{school_country}} ("School", "Client", "you") on {{agreement_date}}.
Agreement reference: {{agreement_reference}}.</p>

<h2>2. Definitions and interpretation</h2>
<p>"Services" means the EduData Hub school management platform and the modules selected in
Schedule 1. "Authorised User" means an individual the School permits to access the Services.
"School Data" means data the School or its users submit to the Services. "Personal Data" has the
meaning given in the applicable data protection law identified in Schedule 6. "Subscription Term"
means the period stated in Schedule 2.</p>

<h2>3. Purpose and scope of services</h2>
<p>EduData Hub grants the School a non-exclusive, non-transferable right to access and use the
Services for its internal educational administration during the Subscription Term, subject to this
Agreement and the Order Form.</p>

<h2>4. SaaS subscription licence</h2>
<p>The licence is limited to the number of students, teachers, administrators and campuses stated in
Schedule 2. The School may not resell, sublicense, reverse engineer or use the Services to build a
competing product.</p>

<h2>5. Selected services and modules</h2>
<p>The modules selected by the School are: {{selected_modules}}. Modules not listed are not
included. Additional modules are added through a Change Request Form (Document 11).</p>

<h2>6. Authorised users and permitted access</h2>
<p>The School is responsible for issuing, reviewing and revoking Authorised User accounts, and for
ensuring that only authorised representatives sign commercial documents. Ordinary teaching, parent
and student accounts have no authority to vary this Agreement.</p>

<h2>7. School responsibilities</h2>
<p>The School will: (a) provide accurate registration and contact information; (b) maintain the
lawful basis for processing Personal Data it uploads; (c) obtain any consent required for children's
data; (d) keep credentials confidential; (e) use the Services in accordance with applicable law.</p>

<h2>8. EduData Hub responsibilities</h2>
<p>EduData Hub will provide the Services with reasonable skill and care, maintain the security
measures described in the Security &amp; Confidentiality Agreement, and provide support in
accordance with the Service Level Agreement.</p>

<h2>9. Subscription fees and payment obligations</h2>
<p>Fees are stated in Schedule 2. Subscription fee: {{subscription_fee}} per
{{billing_frequency}}, plus implementation fee {{implementation_fee}} and applicable taxes
({{tax_rate}}). Invoices are payable within the period stated on the invoice. Late payment may
result in suspension under clause 19.</p>

<h2>10. Taxes and applicable currency</h2>
<p>All amounts are stated in {{currency}} and are exclusive of applicable taxes unless expressly
stated. Each party bears its own taxes. Withholding tax obligations are handled as required by the
governing law.</p>

<h2>11. Subscription duration and renewal</h2>
<p>The Subscription Term runs from {{subscription_start_date}} to {{subscription_end_date}}.
Renewal is governed by the Renewal &amp; Cancellation Form (Document 12) and the Order Form.
EduData Hub will issue a renewal reminder before expiry.</p>

<h2>12. Service availability and maintenance</h2>
<p>Availability, maintenance windows and support commitments are set out in the Service Level
Agreement. The School accepts that planned maintenance may temporarily interrupt the Services.</p>

<h2>13. Intellectual property ownership</h2>
<p>EduData Hub owns the Services, software, documentation and all associated intellectual property.
The School receives only the licence granted in clause 4.</p>

<h2>14. School data ownership and usage restrictions</h2>
<p>The School owns School Data. EduData Hub processes School Data only to provide the Services, to
secure and support them, and as required by law. EduData Hub will not sell School Data or use it for
unrelated advertising.</p>

<h2>15. Confidentiality</h2>
<p>Each party will protect the other's confidential information using at least reasonable care and
will use it only for the purposes of this Agreement.</p>

<h2>16. Data protection obligations</h2>
<p>The parties' data protection obligations are set out in the Data Processing Agreement
(Document 3) and the Data Processing Schedule (Document 4), which form part of this Agreement.</p>

<h2>17. Information security</h2>
<p>EduData Hub maintains the administrative, technical and physical safeguards described in the
Security &amp; Confidentiality Agreement. Security commitments are limited to controls actually
implemented and verified by EduData Hub.</p>

<h2>18. Third-party services and subprocessors</h2>
<p>EduData Hub may engage the subprocessors listed in the Subprocessor Register (Document 5).
EduData Hub remains responsible for its subprocessors' performance of their data protection
obligations and will notify the School of material changes where required.</p>

<h2>19. Service suspension</h2>
<p>EduData Hub may suspend access for non-payment, material breach, security risk or legal
requirement, after notice where practicable. Suspension does not delete School Data.</p>

<h2>20. Termination</h2>
<p>Either party may terminate for material breach not remedied within thirty (30) days of notice, or
on insolvency of the other party. Termination takes effect as recorded in the Renewal &amp;
Cancellation Form.</p>

<h2>21. Data export and deletion after termination</h2>
<p>On termination the School may request a data export. Export and deletion are recorded in the Data
Return &amp; Deletion Certificate (Document 13). Backup retention and legal retention exceptions are
documented there rather than promised as immediate deletion.</p>

<h2>22. Warranties and disclaimers</h2>
<p>EduData Hub warrants that the Services will be provided with reasonable skill and care. To the
extent permitted by law, all other warranties, including fitness for a particular purpose, are
excluded.</p>

<h2>23. Limitation of liability</h2>
<p>Neither party excludes liability that cannot lawfully be excluded, including liability for death
or personal injury caused by negligence, or fraud. Subject to that, each party's aggregate liability
is limited as agreed in Schedule 5.</p>

<h2>24. Indemnification</h2>
<p>Each party indemnifies the other against third-party claims arising from its own breach of this
Agreement or infringement of third-party rights, subject to the liability limit.</p>

<h2>25. Force majeure</h2>
<p>Neither party is liable for delay caused by events beyond its reasonable control, provided it
notifies the other promptly and mitigates the impact.</p>

<h2>26. Dispute resolution</h2>
<p>The parties will first attempt to resolve disputes through good-faith senior-level discussion. If
unresolved, disputes are referred to the process and forum stated in Schedule 6 for {{governing_law}},
with proceedings in {{dispute_resolution_location}}.</p>

<h2>27. Governing law and jurisdiction</h2>
<p>This Agreement is governed by the laws of {{governing_law}}, and the courts or forum stated in
Schedule 6 have jurisdiction, without prejudice to mandatory consumer or data protection rights.</p>

<h2>28. Notices and communication</h2>
<p>Notices are sent to the contact addresses in the Order Form and to {{support_email}} for EduData
Hub, and are deemed received as stated in the Order Form.</p>

<h2>29. Amendments</h2>
<p>Amendments must be recorded in a signed Change Request Form or a new version of this Agreement.
Published template changes do not amend an executed Agreement.</p>

<h2>30. Entire agreement</h2>
<p>This Agreement, its Schedules and the documents listed in the onboarding pack are the entire
agreement between the parties and replace prior discussions on the same subject.</p>

<h2>31. Signatures</h2>
<table class="sig">
  <tr><td><div class="line">For and on behalf of {{school_name}}<br>
    Name: {{school_representative}}<br>Title: {{school_representative_title}}<br>
    Date: {{signature_date}}</div></td>
   <td><div class="line">For and on behalf of {{edudata_hub_legal_name}}<br>
    Name:<br>Title:<br>Date:</div></td></tr>
</table>

<h2>Schedule 1 — Selected modules</h2>
<p>{{selected_modules}}</p>
<h2>Schedule 2 — Subscription plan and pricing</h2>
<table class="grid"><tr><th>Plan</th><th>Students</th><th>Teachers</th><th>Administrators</th>
<th>Campuses</th><th>Fee</th></tr>
<tr><td>{{subscription_plan}}</td><td>{{student_count}}</td><td>{{teacher_count}}</td>
<td>{{admin_count}}</td><td>{{school_campuses}}</td><td>{{subscription_fee}}</td></tr></table>
<p>Implementation fee: {{implementation_fee}}. Tax: {{tax_rate}}. Total first invoice:
{{total_first_invoice}}. Billing frequency: {{billing_frequency}}.</p>
<h2>Schedule 3 — Implementation scope</h2>
<p>Configuration, data migration, training and go-live are described in the Implementation &amp;
Data Migration Form (Document 8) and the Go-Live Acceptance Form (Document 10).</p>
<h2>Schedule 4 — Support arrangements</h2>
<p>Support hours: {{sla_support_hours}}. Response target: {{sla_response_target}}. Resolution
target: {{sla_resolution_target}}. Support contact: {{support_email}}.</p>
<h2>Schedule 5 — Liability, insurance and commercial terms</h2>
<p>Liability limits, insurance arrangements and any negotiated commercial terms must be completed
and reviewed before this Agreement is published for signature.</p>
<h2>Schedule 6 — Country-specific legal terms</h2>
<p>Governing law: {{governing_law}}. Dispute resolution forum: {{dispute_resolution_location}}.
Data hosting location: {{data_hosting_location}}. Applicable data protection framework and any
mandatory local formalities must be completed by the reviewer for this jurisdiction.</p>
""")

    add("order_form", "School Subscription Order Form", """
<h2>1. School details</h2>
<table class="grid">
<tr><th>Field</th><th>Detail</th></tr>
<tr><td>Registered school name</td><td>{{school_name}}</td></tr>
<tr><td>Trading name</td><td>{{school_trading_name}}</td></tr>
<tr><td>Registration number</td><td>{{school_registration_number}}</td></tr>
<tr><td>Country of registration</td><td>{{school_country}}</td></tr>
<tr><td>Physical address</td><td>{{school_address}}</td></tr>
<tr><td>Postal address</td><td>{{school_postal_address}}</td></tr>
<tr><td>Official email</td><td>{{school_contact_email}}</td></tr>
<tr><td>Telephone</td><td>{{school_contact_phone}}</td></tr>
<tr><td>Website</td><td>{{school_website}}</td></tr>
<tr><td>Number of campuses</td><td>{{school_campuses}}</td></tr>
<tr><td>Authorised representative</td><td>{{school_representative}} ({{school_representative_title}})</td></tr>
</table>
<h2>2. Subscription information</h2>
<table class="grid">
<tr><th>Item</th><th>Detail</th></tr>
<tr><td>Selected plan</td><td>{{subscription_plan}}</td></tr>
<tr><td>Selected modules</td><td>{{selected_modules}}</td></tr>
<tr><td>Students / Teachers / Administrators</td><td>{{student_count}} / {{teacher_count}} / {{admin_count}}</td></tr>
<tr><td>Campuses</td><td>{{school_campuses}}</td></tr>
<tr><td>Start date</td><td>{{subscription_start_date}}</td></tr>
<tr><td>End date</td><td>{{subscription_end_date}}</td></tr>
<tr><td>Billing frequency</td><td>{{billing_frequency}}</td></tr>
<tr><td>Currency</td><td>{{currency}}</td></tr>
<tr><td>Subscription amount</td><td>{{subscription_fee}}</td></tr>
<tr><td>Implementation charges</td><td>{{implementation_fee}}</td></tr>
<tr><td>Applicable taxes</td><td>{{tax_rate}}</td></tr>
<tr><td>Total first invoice</td><td>{{total_first_invoice}}</td></tr>
<tr><td>Payment method</td><td>As agreed with EduData Hub finance</td></tr>
<tr><td>Renewal conditions</td><td>Renewal is confirmed through Document 12 before expiry; the
Subscription does not renew silently without a recorded decision.</td></tr>
</table>
<h2>3. Acceptance</h2>
<p>By signing below the School confirms that the details above are correct and that the signatory is
authorised to bind the School.</p>
<table class="sig"><tr>
<td><div class="line">School: {{school_name}}<br>Name: {{school_representative}}<br>
Title: {{school_representative_title}}<br>Date: {{signature_date}}</div></td>
<td><div class="line">EduData Hub: {{edudata_hub_legal_name}}<br>Name:<br>Title:<br>Date:</div></td>
</tr></table>
""")

    add("dpa", "Data Processing Agreement", """
<h2>1. Roles of the parties</h2>
<p>For the processing described in the Data Processing Schedule, the School acts as controller (or
as processor where it processes on behalf of another controller) and {{edudata_hub_legal_name}} acts
as processor. Where EduData Hub independently determines the purposes of processing — for example
account administration, billing records, security logging and statutory compliance — EduData Hub
acts as an independent controller for that processing. Roles are assessed per processing activity in
the Data Processing Schedule and are not assumed to be uniform.</p>
<h2>2. Subject matter and duration</h2>
<p>Processing covers the provision of the Services for the Subscription Term and the documented
wind-down period.</p>
<h2>3. Nature and purpose of processing</h2>
<p>Processing is required to host, secure, support, back up and make available the School's records,
and for the purposes recorded in the Schedule.</p>
<h2>4. Categories of personal data and data subjects</h2>
<p>As recorded in the Data Processing Schedule, including student, parent/guardian, teacher, staff
and applicant records, with particular care for children's data.</p>
<h2>5. Documented instructions</h2>
<p>EduData Hub processes personal data only on the School's documented instructions, including
international transfer instructions, unless required otherwise by law (in which case EduData Hub will
inform the School unless legally prohibited).</p>
<h2>6. Confidentiality and authorised personnel</h2>
<p>Personnel authorised to process personal data are bound by confidentiality obligations and access
is limited by role.</p>
<h2>7. Security safeguards</h2>
<p>EduData Hub implements the measures described in the Security &amp; Confidentiality Agreement,
limited to controls actually implemented and verified.</p>
<h2>8. Subprocessors</h2>
<p>The School authorises the subprocessors listed in the Subprocessor Register. EduData Hub will give
notice of additions or replacements where required, with an opportunity to object on reasonable data
protection grounds.</p>
<h2>9. Data-subject requests</h2>
<p>EduData Hub will provide reasonable assistance to the School in responding to data-subject
requests, taking into account the nature of the processing.</p>
<h2>10. Data breach cooperation</h2>
<p>EduData Hub will notify the School without undue delay after becoming aware of a personal data
breach affecting School data, and will provide information reasonably required for the School's
regulatory notifications.</p>
<h2>11. Data protection impact assessments and regulatory cooperation</h2>
<p>EduData Hub will provide reasonable assistance with impact assessments and prior consultations
with supervisory authorities, at the School's cost where the request is substantial.</p>
<h2>12. Audits and compliance evidence</h2>
<p>The School may request information reasonably necessary to demonstrate compliance, subject to
confidentiality and no more than once per year unless a breach or regulator requires otherwise.</p>
<h2>13. International transfers</h2>
<p>Transfers outside the School's jurisdiction rely on the transfer mechanism recorded for that
jurisdiction in the applicable addendum or Schedule 6 of the Master Agreement. A generic consent
clause is not used as a substitute for a required transfer safeguard.</p>
<h2>14. Retention, return and deletion</h2>
<p>Personal data is retained as recorded in the Schedule and the Data Return &amp; Deletion
Certificate. Backup retention periods and legal retention exceptions are documented, not waived.</p>
<h2>15. Termination of processing</h2>
<p>On termination EduData Hub will return or delete personal data as instructed, subject to legal
retention obligations, and certify completion in the Data Return &amp; Deletion Certificate.</p>
<h2>16. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">School: {{school_name}}<br>Name: {{school_representative}}<br>
Title: {{school_representative_title}}<br>Date: {{signature_date}}</div></td>
<td><div class="line">Processor: {{edudata_hub_legal_name}}<br>Name:<br>Title:<br>Date:</div></td>
</tr></table>
""")

    add("dpa_schedule", "Data Processing Schedule", """
<h2>1. Purpose of this schedule</h2>
<p>This schedule records the personal data processed for {{school_name}} under agreement
{{agreement_reference}}. Rows are maintained in the Client Onboarding module and reflect the actual
configuration for this client.</p>
<h2>2. Processing activities</h2>
{{dpa_schedule_table}}
<h2>3. Children's personal data</h2>
<p>Student records concern children. The School confirms it has a lawful basis and any required
authorisations for the processing of children's data, and will not instruct processing that is
incompatible with the best interests of the child.</p>
<h2>4. Storage and retention</h2>
<p>Data hosting location: {{data_hosting_location}}. Retention: {{retention_summary}}</p>
""")

    add("subprocessor_register", "Subprocessor Register", """
<h2>1. Register</h2>
<p>The following subprocessors support the EduData Hub Services. Only providers actually engaged are
listed; entries are maintained in the Subprocessor Register tab of Client Onboarding.</p>
{{subprocessor_table}}
<h2>2. Change notification</h2>
<p>EduData Hub will notify affected Schools of material changes to this register where the Data
Processing Agreement requires it, and records each review date.</p>
""")

    add("security", "Security & Confidentiality Agreement", """
<h2>1. Confidential information</h2>
<p>Confidential information includes School Data, credentials, commercial terms and any information
marked confidential.</p>
<h2>2. Permitted access and user responsibilities</h2>
<p>Access is limited to personnel and subprocessors who need it to provide the Services. Users must
protect their credentials and report suspected compromise.</p>
<h2>3. Authentication and role-based permissions</h2>
<p>The platform enforces role-based permissions, tenant isolation between schools, and authenticated
access to administrative functions. Controls listed here are those actually implemented; no
certification (such as ISO 27001 or SOC 2) is claimed unless separately evidenced.</p>
<h2>4. Encryption, logging and backups</h2>
<p>Transport security, access logging and backup procedures are described as implemented for this
deployment. Data hosting location: {{data_hosting_location}}.</p>
<h2>5. Data segregation</h2>
<p>Each school's records are separated at application level; every module scopes records to the
signed-in tenant.</p>
<h2>6. Incident management</h2>
<p>Security incidents are triaged, contained and notified as required by the Data Processing
Agreement and applicable law.</p>
<h2>7. Return and deletion</h2>
<p>On termination, confidential information is returned or deleted as recorded in the Data Return
&amp; Deletion Certificate.</p>
<h2>8. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">{{school_name}}<br>{{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">{{edudata_hub_legal_name}}<br>Name:<br>Date:</div></td></tr></table>
""")

    add("sla", "Service Level Agreement", """
<h2>1. Availability target</h2>
<p>Target platform availability: {{sla_uptime_target}} measured monthly, excluding scheduled
maintenance and events outside EduData Hub's reasonable control.</p>
<h2>2. Maintenance</h2>
<p>Scheduled maintenance is announced in advance where practicable. Emergency maintenance may occur
without notice to protect the platform or data.</p>
<h2>3. Support channels and hours</h2>
<p>Support is available at {{support_email}} during {{sla_support_hours}}.</p>
<h2>4. Incident severity and targets</h2>
<table class="grid"><tr><th>Severity</th><th>Definition</th><th>Response target</th><th>Resolution target</th></tr>
<tr><td>Sev 1</td><td>Platform unavailable or data at risk</td><td>{{sla_response_target}}</td>
<td>{{sla_resolution_target}}</td></tr>
<tr><td>Sev 2</td><td>Major function degraded</td><td>1 business day</td><td>5 business days</td></tr>
<tr><td>Sev 3</td><td>Minor issue or question</td><td>2 business days</td><td>Next release</td></tr>
</table>
<p>Response time is the time to acknowledge and begin work; resolution time is the time to restore
the service. They are distinct commitments.</p>
<h2>5. Escalation</h2>
<p>Unresolved Sev 1 incidents are escalated to the Control Tower account owner and reviewed daily.</p>
<h2>6. Backup and disaster recovery</h2>
<p>Backups and recovery arrangements are described as implemented for this deployment; recovery
objectives are not guaranteed beyond what is documented here.</p>
<h2>7. Service credits and exclusions</h2>
<p>Any service credits or remedies must be agreed in writing for this client. The SLA excludes
outages caused by the School's systems, misuse, third-party networks or force majeure.</p>
""")

    add("implementation", "Implementation & Data Migration Form", """
<h2>1. School profile verification</h2>
<p>Registered name: {{school_name}}. Registration number: {{school_registration_number}}.
Country: {{school_country}}.</p>
<h2>2. Selected modules</h2>
<p>{{selected_modules}}</p>
<h2>3. Existing software and migration requirements</h2>
<table class="grid"><tr><th>Area</th><th>Requirement</th><th>Responsibility</th></tr>
<tr><td>Student records</td><td>Import and validation</td><td>School provides data; EduData Hub imports</td></tr>
<tr><td>Staff records</td><td>Import and validation</td><td>School provides data; EduData Hub imports</td></tr>
<tr><td>Academic history</td><td>As agreed in the project plan</td><td>Joint</td></tr>
<tr><td>Financial records</td><td>Opening balances only</td><td>School confirms balances</td></tr>
<tr><td>Existing documents</td><td>Upload to document store</td><td>School</td></tr>
</table>
<h2>4. Data import format and validation</h2>
<p>Data is supplied using the current EduData Hub import templates. The School validates imported
records before go-live acceptance.</p>
<h2>5. Configuration, training and integrations</h2>
<p>Configuration of modules, administrator accounts, training sessions and integrations are tracked
as implementation tasks in Client Onboarding.</p>
<h2>6. Milestones and fees</h2>
<p>Implementation fee: {{implementation_fee}}. Expected go-live date: recorded in the implementation
project. Milestones are tracked in the Implementation tab.</p>
<h2>7. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">School: {{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">EduData Hub: Name / Date</div></td></tr></table>
""")

    add("authorised_admin", "Authorised Administrator Form", """
<h2>1. Purpose</h2>
<p>This form records the individuals authorised by {{school_name}} to administer the EduData Hub
account and, where stated, to sign commercial documents. Ordinary teacher, parent and student
accounts have no commercial authority.</p>
<h2>2. Authorised representatives</h2>
<table class="grid"><tr><th>Name</th><th>Designation</th><th>Email</th><th>Authority level</th>
<th>Responsibilities</th><th>Approval permissions</th></tr>
<tr><td>{{school_representative}}</td><td>{{school_representative_title}}</td>
<td>{{school_representative_email}}</td><td>Primary</td><td>Account administration</td>
<td>Commercial documents (subject to written authorisation)</td></tr>
<tr><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td><td>Secondary</td><td>&nbsp;</td><td>&nbsp;</td></tr>
</table>
<h2>3. Declaration</h2>
<p>The School confirms that the persons listed are authorised and will notify EduData Hub promptly of
any change. Signatory: {{school_representative}}, {{school_representative_title}}, {{signature_date}}.</p>
""")

    add("go_live", "Go-Live Acceptance Form", """
<h2>1. Acceptance checklist</h2>
<table class="grid"><tr><th>Item</th><th>Status</th></tr>
<tr><td>School account configuration</td><td>To be confirmed by the School</td></tr>
<tr><td>Selected modules enabled</td><td>{{selected_modules}}</td></tr>
<tr><td>User accounts provisioned</td><td>To be confirmed</td></tr>
<tr><td>Data migration completed</td><td>To be confirmed</td></tr>
<tr><td>Data validation completed</td><td>To be confirmed</td></tr>
<tr><td>Staff training delivered</td><td>To be confirmed</td></tr>
<tr><td>Functional testing completed</td><td>To be confirmed</td></tr>
<tr><td>Access permissions reviewed</td><td>To be confirmed</td></tr>
<tr><td>Support contacts shared</td><td>{{support_email}}</td></tr>
</table>
<h2>2. Outstanding issues and conditions</h2>
<p>Any outstanding issues must be listed here before acceptance. Agreed go-live date: ______________.</p>
<h2>3. Acceptance</h2>
<p>Signing this form records the School's acceptance of the configured service. It does not by itself
activate the subscription: activation follows the Control Tower approval and the existing
subscription workflow.</p>
<table class="sig"><tr>
<td><div class="line">School acceptance<br>Name: {{school_representative}}<br>
Title: {{school_representative_title}}<br>Date: {{signature_date}}</div></td>
<td><div class="line">EduData Hub approval<br>Name:<br>Title:<br>Date:</div></td></tr></table>
""")

    add("change_request", "Change Request Form", """
<h2>1. Requested change</h2>
<p>School: {{school_name}}. Agreement: {{agreement_reference}}. Description of the requested change
(additional modules, upgrade, campuses, users, integrations, configuration, training, custom
development or other services):</p>
<p>______________________________________________________________________________</p>
<h2>2. Business reason and timing</h2>
<p>Business reason: ______________________. Requested completion date: ______________.</p>
<h2>3. Impact assessment</h2>
<table class="grid"><tr><th>Area</th><th>Assessment</th></tr>
<tr><td>Cost implications</td><td>&nbsp;</td></tr>
<tr><td>Security and privacy implications</td><td>&nbsp;</td></tr>
<tr><td>Implementation impact</td><td>&nbsp;</td></tr>
<tr><td>Subscription / module changes</td><td>&nbsp;</td></tr>
</table>
<h2>4. Approval</h2>
<p>Approved changes are applied to the existing subscription and module configuration; rejected
requests are recorded with the reason.</p>
<table class="sig"><tr>
<td><div class="line">School: {{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">EduData Hub: Name / Date</div></td></tr></table>
""")

    add("renewal_cancellation", "Renewal & Cancellation Form", """
<h2>1. Existing agreement</h2>
<p>School: {{school_name}}. Agreement reference: {{agreement_reference}}. Current plan:
{{subscription_plan}}. Current modules: {{selected_modules}}. Expiry date:
{{subscription_end_date}}.</p>
<h2>2. Decision</h2>
<p>Renewal / cancellation decision and requested plan: ______________________________.
Additional modules requested: ______________________________.</p>
<h2>3. Cancellation (if applicable)</h2>
<p>Reason for cancellation (voluntary): ______________________________. Requested termination date:
______________. Outstanding payments: ______________. Data export required: Yes / No. Transition
support requested: Yes / No.</p>
<div class="callout">Submitting a cancellation request never deletes school data. Export and deletion
follow the Data Return &amp; Deletion Certificate and applicable retention obligations.</div>
<h2>4. Authorisation and approval</h2>
<table class="sig"><tr>
<td><div class="line">School: {{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">EduData Hub approval: Name / Date</div></td></tr></table>
""")

    add("data_return", "Data Return & Deletion Certificate", """
<h2>1. School and agreement</h2>
<p>School: {{school_name}}. Agreement: {{agreement_reference}}.</p>
<h2>2. Export record</h2>
<table class="grid"><tr><th>Item</th><th>Detail</th></tr>
<tr><td>Data export request date</td><td>&nbsp;</td></tr>
<tr><td>Export completion date</td><td>&nbsp;</td></tr>
<tr><td>Export format</td><td>&nbsp;</td></tr>
<tr><td>Data categories exported</td><td>&nbsp;</td></tr>
<tr><td>Delivery method</td><td>&nbsp;</td></tr>
<tr><td>School receipt confirmation</td><td>&nbsp;</td></tr>
</table>
<h2>3. Deletion record</h2>
<table class="grid"><tr><th>Item</th><th>Detail</th></tr>
<tr><td>Active-system deletion date</td><td>&nbsp;</td></tr>
<tr><td>Backup retention arrangements</td><td>&nbsp;</td></tr>
<tr><td>Legal retention exceptions</td><td>&nbsp;</td></tr>
<tr><td>Deletion completion status</td><td>&nbsp;</td></tr>
<tr><td>Responsible officer</td><td>&nbsp;</td></tr>
</table>
<div class="callout">Deletion from live systems is recorded on the date shown. Backups are retained
for the period documented above; immediate deletion of backups is not promised where the backup
architecture does not support it.</div>
<h2>4. Certification</h2>
<table class="sig"><tr>
<td><div class="line">Certified by (EduData Hub): Name / Title / Date</div></td>
<td><div class="line">School acknowledgement: {{school_representative}} / Date</div></td></tr></table>
""")

    add("signature_record", "Electronic Signature & Contract Execution Record", """
<h2>1. Document</h2>
<table class="grid"><tr><th>Field</th><th>Value</th></tr>
<tr><td>Document title</td><td>{{document_title}}</td></tr>
<tr><td>Document reference</td><td>{{document_reference}}</td></tr>
<tr><td>Document version</td><td>{{document_version}}</td></tr>
<tr><td>Document hash (SHA-256)</td><td>{{document_hash}}</td></tr>
<tr><td>School</td><td>{{school_name}}</td></tr>
<tr><td>Signatory</td><td>{{school_representative}}</td></tr>
<tr><td>Designation</td><td>{{school_representative_title}}</td></tr>
<tr><td>Signatory email</td><td>{{school_representative_email}}</td></tr>
</table>
<h2>2. Execution</h2>
<table class="grid"><tr><th>Field</th><th>Value</th></tr>
<tr><td>Authority confirmed</td><td>{{authority_confirmed}}</td></tr>
<tr><td>Signature method</td><td>{{signature_method}}</td></tr>
<tr><td>Date and time</td><td>{{signed_at}}</td></tr>
<tr><td>Time zone</td><td>{{signature_timezone}}</td></tr>
<tr><td>Signature evidence</td><td>{{signature_evidence}}</td></tr>
<tr><td>Document status</td><td>{{document_status}}</td></tr>
<tr><td>Provider countersignature</td><td>{{provider_countersignature}}</td></tr>
<tr><td>Final execution date</td><td>{{final_execution_date}}</td></tr>
</table>
<h2>3. Audit trail</h2>
{{signature_audit_table}}
""")

    # International variants -------------------------------------------------
    add("master_saas", "Master SaaS Subscription & Services Agreement (International)", """
<h2>1. Parties and governing law</h2>
<p>This Agreement is between {{edudata_hub_legal_name}} ("Provider") and {{school_name}}
("Client") and is governed by the laws of {{governing_law}}. Disputes are referred to
{{dispute_resolution_location}}. The parties expressly may vary the governing law and forum by
written agreement before signature.</p>
<h2>2. Services and licence</h2>
<p>Provider grants Client a non-exclusive, non-transferable right to use the selected modules
({{selected_modules}}) for its internal educational administration during the Subscription Term,
subject to the Order Form.</p>
<h2>3. Fees</h2>
<p>Fees are {{subscription_fee}} per {{billing_frequency}} plus implementation fee
{{implementation_fee}}, exclusive of taxes, in {{currency}}. Total first invoice:
{{total_first_invoice}}.</p>
<h2>4. Data protection and international transfers</h2>
<p>The Data Processing Agreement applies. Where personal data is transferred from the Client's
jurisdiction, the transfer mechanism required by that jurisdiction (for example an adequacy
decision, Standard Contractual Clauses or the UK International Data Transfer Addendum) must be
recorded in the applicable addendum before processing begins. A generic consent clause is not used
as a substitute.</p>
<h2>5. Client obligations</h2>
<p>Client is responsible for its lawful basis, its authorised users, and the accuracy of the
information it supplies, including children's data.</p>
<h2>6. Security, confidentiality and subprocessors</h2>
<p>Provider maintains the safeguards described in the Security &amp; Confidentiality Agreement and
uses the subprocessors in the Subprocessor Register. No certification is claimed unless separately
evidenced.</p>
<h2>7. Term, termination and data return</h2>
<p>The Subscription Term runs from {{subscription_start_date}} to {{subscription_end_date}}.
Termination and data return follow the Renewal &amp; Cancellation Form and the Data Return &amp;
Deletion Certificate.</p>
<h2>8. Liability, force majeure and notices</h2>
<p>Liability limits, force majeure and notice provisions are as recorded in the Schedules and must
be reviewed for the Client's jurisdiction. Notices: {{support_email}}.</p>
<h2>9. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">Client: {{school_name}}<br>Name: {{school_representative}}<br>
Title: {{school_representative_title}}<br>Date: {{signature_date}}</div></td>
<td><div class="line">Provider: {{edudata_hub_legal_name}}<br>Name:<br>Title:<br>Date:</div></td>
</tr></table>
""", jurisdiction="international", key="master_saas-international")

    add("dpa", "Data Processing Agreement (International)", """
<h2>1. Roles</h2>
<p>Roles are assessed per processing activity. For school records the Client is controller and
{{edudata_hub_legal_name}} is processor; where Provider determines purposes independently (billing,
account administration, security, statutory compliance) it acts as controller for that processing.</p>
<h2>2. Instructions and scope</h2>
<p>Provider processes personal data only on documented instructions, as recorded in the Data
Processing Schedule for {{school_name}}.</p>
<h2>3. Security and personnel</h2>
<p>Provider implements the safeguards described in the Security &amp; Confidentiality Agreement and
restricts access to authorised personnel bound by confidentiality.</p>
<h2>4. Subprocessors</h2>
<p>Subprocessors are listed in the Subprocessor Register, with notice of material changes where
required by applicable law.</p>
<h2>5. Data-subject rights, breach and impact assessments</h2>
<p>Provider assists the Client with data-subject requests, breach notification and impact assessments
taking into account the nature of the processing.</p>
<h2>6. International transfers</h2>
<p>Transfers rely on the mechanism recorded in the applicable jurisdictional addendum (EU/EEA, UK or
US). No transfer occurs without that mechanism being documented.</p>
<h2>7. Retention, return and deletion</h2>
<p>Retention is as recorded in the Schedule; return and deletion are certified in Document 13,
including backup retention and legal exceptions.</p>
<h2>8. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">Client: {{school_name}}<br>{{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">Processor: {{edudata_hub_legal_name}}<br>Name / Date</div></td></tr></table>
""", jurisdiction="international", key="dpa-international")

    add("dpa", "EU/EEA Data Processing Addendum (Article 28 GDPR)", """
<h2>1. Application</h2>
<p>This addendum applies where the General Data Protection Regulation (EU) 2016/679 applies to the
processing of personal data for {{school_name}}. It supplements the Data Processing Agreement; in
case of conflict on GDPR matters, this addendum prevails.</p>
<h2>2. Article 28(3) terms</h2>
<p>Provider processes personal data only on documented instructions, ensures confidentiality,
implements Article 32 security measures, assists with data-subject rights, breach notification,
impact assessments, and deletes or returns data at the end of provision, subject to Union or Member
State law retention requirements.</p>
<h2>3. Subprocessors</h2>
<p>Subprocessors are listed in the Subprocessor Register. Provider imposes equivalent data protection
obligations by contract and gives the Client the opportunity to object to changes.</p>
<h2>4. International transfers</h2>
<p>Where personal data is transferred outside the EEA without an adequacy decision, the parties adopt
the European Commission's Standard Contractual Clauses (Module Two: controller to processor) together
with the required annexes completed for this engagement. Transfer impact assessments are recorded
before transfers begin.</p>
<h2>5. Audits</h2>
<p>The Client may audit or inspect compliance evidence no more than once a year, or more often where
required by a supervisory authority or following a breach.</p>
<h2>6. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">Controller: {{school_name}}<br>{{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">Processor: {{edudata_hub_legal_name}}<br>Name / Date</div></td></tr></table>
""", jurisdiction="eu", key="dpa-eu-addendum")

    add("dpa", "UK Data Processing Addendum (UK GDPR)", """
<h2>1. Application</h2>
<p>This addendum applies where the UK GDPR and the Data Protection Act 2018 apply to the processing
of personal data for {{school_name}}.</p>
<h2>2. Processor obligations</h2>
<p>Provider complies with the UK GDPR processor obligations, processes only on documented
instructions, implements appropriate security, and assists with data-subject rights, breach
notification and impact assessments.</p>
<h2>3. International transfers</h2>
<p>Where restricted transfers are made, the parties adopt the UK International Data Transfer
Agreement or the Addendum to the EU Standard Contractual Clauses, completed for this engagement, and
record a transfer risk assessment before transfers begin.</p>
<h2>4. Subprocessors and audits</h2>
<p>Subprocessors are listed in the Subprocessor Register with equivalent obligations. Audit rights
follow the Data Processing Agreement.</p>
<h2>5. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">Controller: {{school_name}}<br>{{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">Processor: {{edudata_hub_legal_name}}<br>Name / Date</div></td></tr></table>
""", jurisdiction="uk", key="dpa-uk-addendum")

    add("dpa", "US Education Data Addendum (FERPA / COPPA where applicable)", """
<h2>1. Application</h2>
<p>This addendum applies only where United States federal or state education privacy law applies to
{{school_name}}. The Client confirms which laws apply; EduData Hub does not assume FERPA or COPPA
applies to every US client.</p>
<h2>2. School official status</h2>
<p>Where the Client is subject to FERPA, EduData Hub acts as a school official with legitimate
educational interest, under the Client's direct control, and uses education records only to provide
the Services.</p>
<h2>3. Children under 13</h2>
<p>Where COPPA applies, the Client is responsible for obtaining verifiable parental consent. EduData
Hub does not collect personal information directly from children outside the Client's instruction.</p>
<h2>4. State student privacy laws</h2>
<p>Additional state-specific terms required by the Client's jurisdiction are recorded as a schedule to
this addendum before processing begins.</p>
<h2>5. Signatures</h2>
<table class="sig"><tr>
<td><div class="line">Client: {{school_name}}<br>{{school_representative}}<br>{{signature_date}}</div></td>
<td><div class="line">Provider: {{edudata_hub_legal_name}}<br>Name / Date</div></td></tr></table>
""", jurisdiction="us", key="dpa-us-addendum")

    return rows


def seed_templates(user=None):
    """Create the seeded catalogue once. Never overwrites existing versions."""
    from .models import DocumentTemplate

    created = 0
    for row in _templates():
        exists = DocumentTemplate.objects.filter(
            doc_type=row["doc_type"], jurisdiction=row["jurisdiction"], version=1,
        ).exists()
        if exists:
            continue
        DocumentTemplate.objects.create(
            key=row["key"], doc_type=row["doc_type"], title=row["title"],
            jurisdiction=row["jurisdiction"], version=1, body=row["body"],
            status="draft", created_by=user,
            notes="Seeded template — review and publish before use with clients.",
        )
        created += 1
    return created


DEFAULT_PROCESSING_ACTIVITIES = [
    ("Student identification information", "Enrolment, identity, class placement",
     "Students", "Name, admission number, date of birth, gender, photograph",
     "Collect, store, retrieve, update", "School admin, teachers", "As set by the School", True),
    ("Parent and guardian information", "Communication and emergency contact",
     "Parents / guardians", "Name, relationship, phone, email, address",
     "Collect, store, retrieve, update", "School admin", "As set by the School", False),
    ("Teacher and staff information", "Employment and account administration",
     "Teachers, staff", "Name, contact details, role, TSC/registration number",
     "Collect, store, retrieve, update", "School admin, Control Tower support", "As set by the School", False),
    ("Academic records", "Teaching, assessment and reporting",
     "Students", "Subjects, marks, grades, teacher remarks",
     "Collect, store, compute, report", "Teachers, school admin", "As set by the School", True),
    ("Examination results", "Examination administration and reporting",
     "Students", "Exam entries, scores, rankings",
     "Collect, store, compute, publish", "Teachers, school admin", "As set by the School", True),
    ("Attendance information", "Attendance monitoring and reporting",
     "Students", "Daily attendance, absence reasons",
     "Collect, store, report", "Teachers, school admin", "As set by the School", True),
    ("Financial and payment records", "Fees, invoicing and reconciliation",
     "Students, parents/guardians", "Fee balances, payments, receipts, invoice details",
     "Collect, store, reconcile, report", "School finance, school admin", "Statutory retention period", False),
    ("Health or accommodation information", "Welfare, clinic and boarding management (where enabled)",
     "Students", "Clinic visits, allergies, medication, dormitory allocation",
     "Collect, store, restrict access", "School nurse, boarding staff", "As set by the School", True),
    ("Behaviour and disciplinary records", "Discipline management and pastoral care",
     "Students", "Incident records, sanctions, counselling notes",
     "Collect, store, restrict access", "School admin, counsellor", "As set by the School", True),
    ("Communication records", "Messaging, notifications and support",
     "Users of the platform", "Messages, email/SMS logs, notification history",
     "Collect, store, deliver", "School admin, Control Tower support", "As set by the School", False),
    ("Authentication and system activity", "Security, audit and access control",
     "Users of the platform", "Login events, role, IP address where lawful, module activity",
     "Collect, store, monitor", "Control Tower security", "Security retention period", False),
]
