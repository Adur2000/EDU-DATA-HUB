# Curriculum Intelligence Implementation Audit

This audit compares the current module with the Scheme of Work and Lesson Plan
Builder master specification. Status meanings:

- **Implemented** — usable in the current application.
- **Partial** — a working foundation exists, but the complete specification is
  not yet covered.
- **Not implemented** — no production implementation exists yet.

## 1. Primary objective

| Requirement | Status | Current implementation |
|---|---|---|
| Upload curriculum PDFs | Implemented | Control Tower users can upload PDF documents. |
| Extract and structure curriculum content | Partial | All PDF pages are read and divided into typed sections using heading classification. OCR and complex table extraction are not included. |
| Upload academic calendar PDFs | Partial | The PDF can be stored, but calendar dates and events are currently entered manually. |
| Generate academic weeks | Implemented | Calendar start/end dates generate numbered weeks and weekday counts. |
| Generate Schemes of Work | Implemented | Weekly entries are generated from matching uploaded curriculum sections. |
| Generate Lesson Plans | Implemented | Lesson plans are generated from a selected Scheme of Work entry. |
| DOCX and PDF export | Implemented | Schemes and lesson plans both export to DOCX and PDF. |
| Curriculum updates without code changes | Implemented | Curricula, versions, levels, grades, learning areas, and documents are database records. |
| Never hardcode CBC content | Implemented | No CBC learning content is embedded in source code. |

## 2. Curriculum Intelligence engine

| Requirement | Status | Current implementation |
|---|---|---|
| Curriculum, version, level, grade, learning area | Implemented | Dedicated database models are included. |
| Subject classification | Partial | Uploaded documents use a curriculum Learning Area; generated schemes link to the existing school Subject model. |
| Curriculum document/parser/knowledge base | Implemented | Documents, extracted text, structured sections, metadata, and page provenance are stored. |
| CBC, 8-4-4, Cambridge, IGCSE, IB, future curricula | Implemented | Curriculum types are data-driven, not fixed choices in code. |
| Curriculum AI service | Not implemented | Current generation uses local, deterministic retrieval rather than an external AI model. |

## 3. PDF curriculum importer

| Requirement | Status | Current implementation |
|---|---|---|
| Link document to curriculum, grade, subject, version, publisher, year, status | Implemented | Curriculum, grade, learning area, version, publisher, source year, and processing status are stored. |
| Read every page and extract text | Implemented | `pypdf` reads all pages and saves extracted text. |
| Detect headings and typed curriculum sections | Partial | Strands, sub-strands, outcomes, competencies, values, PCIs, activities, resources, assessments, and notes are classified heuristically. Glossary, examples, and projects do not have dedicated types. |
| Searchable structured knowledge | Implemented | Structured indexed rows exist and generation retrieves them. A tenant-scoped search screen filters by grade, content type and source document, and ranks results through the shared retrieval layer. |
| Store in PostgreSQL | Partial | The models support PostgreSQL through `DATABASE_URL`; Replit development currently uses SQLite. |

## 4. AI curriculum reader and retrieval

| Requirement | Status | Current implementation |
|---|---|---|
| Understand hierarchy and automatically tag sections | Partial | Heading-based classification exists; parent-child hierarchy and AI classification are not complete. |
| Retrieve by grade and subject | Implemented | Generation filters by grade and ranks matching learning-area/section content. |
| Embeddings and vector RAG | Implemented | When `OPENAI_API_KEY` is set, approved sections and resource chunks are embedded; retrieval fuses cosine similarity with keyword ranking as hybrid search and falls back to deterministic keyword ranking without a provider (the active mode is always reported). |
| Ground outputs in uploaded documents | Partial | Scheme fields are copied from retrieved source sections and retain source-section links. Generic lesson-method text is still template-generated. |
| Avoid unsupported curriculum topics | Implemented | Scheme generation fails when matching parsed curriculum evidence is unavailable. |

## 5. Academic calendar engine

| Requirement | Status | Current implementation |
|---|---|---|
| Calendar, version, year, term, week | Implemented | Calendar and week models link to existing AcademicYear and Term records. |
| Holiday, half-term, public holiday, closure, examination, conference events | Not implemented | Dedicated event records and working-day exclusions are not included. |
| Parse dates from Ministry calendar PDF | Not implemented | Dates are entered manually. |
| Automatically create Week 1 through Week N | Implemented | Weeks, start/end dates, and weekday counts are generated. |
| Publish global calendars and preserve versions | Implemented | Global or school-specific calendars, version/status fields, and explicit per-school adoption records are included. |

## 6. Timetable integration

| Requirement | Status | Current implementation |
|---|---|---|
| Link a lesson plan to the existing timetable | Implemented | Lesson plans have an optional Timetable link. |
| Automatically inherit teacher, class, subject, time, date, and week | Not implemented | Values are currently selected in the lesson form. |
| Prevent duplicate timetable-derived lessons | Not implemented | No idempotency constraint exists for generated timetable lessons. |

## 7. Scheme of Work builder

| Requirement | Status | Current implementation |
|---|---|---|
| Select year, term, grade, subject, and calendar | Implemented | The Scheme form provides these selections. |
| Load strands, outcomes, competencies, values, PCIs, resources, activities, assessment | Implemented | Scheme entries are populated from typed curriculum sections. |
| Draft, submit, approve, reject | Implemented | Status workflow and role-aware controls exist. |
| Teacher editing | Not implemented | Generated entries currently have a read-only detail view. |
| Duplicate previous year / copy previous term / bulk generation | Not implemented | These workflow actions are not included. |
| Version history | Not implemented | Updated timestamps exist, but immutable revisions are not stored. |
| Timetable-aware generation | Not implemented | Scheme generation uses calendar weeks, not lesson frequency from the timetable. |

## 8. Lesson Plan builder

| Requirement | Status | Current implementation |
|---|---|---|
| Generate from Scheme of Work entry | Implemented | Objectives, activities, resources, assessment, homework, reflection, remediation, and extension are populated. |
| Introduction, teacher/learner activities, differentiation | Implemented | Dedicated fields are generated. |
| Digital resources and safety considerations | Partial | Safety is stored but not automatically populated; there is no separate digital-resources field. |
| Use previous lesson and timetable automatically | Not implemented | No previous-lesson retrieval or timetable inheritance service exists. |
| Teacher editing and approval UI | Partial | Teachers can submit and managers can approve/reject with audited metadata; field-by-field lesson editing is not included. |

## 9. Export

| Requirement | Status | Current implementation |
|---|---|---|
| Scheme DOCX and PDF | Implemented | Download endpoints are available. |
| Print | Partial | PDFs are printable; there is no dedicated browser print view. |
| School name, subject, year, term | Implemented | Included in exports. |
| Logo, teacher, page numbers, header/footer, signatures | Not implemented | These formatting elements still need to be added. |
| Lesson-plan DOCX/PDF | Implemented | The lesson detail screen downloads DOCX and PDF carrying the school header block (teacher name, TSC no., school) and every lesson section. |

## 10. Dashboards and permissions

| Requirement | Status | Current implementation |
|---|---|---|
| Basic counts and recent records | Implemented | Ready documents, weeks, schemes, lessons, and recent records are shown. |
| Teacher pending/current-week/planning dashboard | Implemented | Teachers see the current week, pending plans, planning completeness, and only their own records. |
| School planning, teachers behind, compliance, subject analytics | Implemented | School dashboards calculate planning completeness, lesson-preparation gaps, approvals, subject planning, usage, calendar state, and compliance from tenant-scoped records. |
| Control Tower version adoption and AI-usage statistics | Implemented | The Control Tower reports explicit curriculum/calendar adoption and recorded provider-backed usage; it correctly shows zero and states embeddings are disabled when no calls exist. A live Retrieval & indexing card reports the active mode and embedding coverage, with an idempotent Re-index action (Control Tower only). |
| Control Tower, admin, teacher role gate | Implemented | Control Tower is global, school admins are school-scoped, and teachers/staff require explicit linked-account permissions. |
| Granular SchoolFeatureAccess and ModulePermission integration | Implemented | Curriculum feature access and separate access/manage permissions are exposed in existing governance and staff-permission controls. |

## 11. Technology and scale

| Requirement | Status | Current implementation |
|---|---|---|
| Modular Django architecture | Implemented | The feature is isolated under `modules/curriculum`. |
| PostgreSQL compatibility | Implemented | Standard Django models and JSON fields are PostgreSQL-compatible. |
| Bootstrap 5, HTMX, CKEditor 5, Chart.js | Not implemented | The module currently uses lightweight server-rendered HTML, CSS, and JavaScript. |
| WeasyPrint | Not implemented | Existing project dependency `xhtml2pdf` is used for PDF generation. |
| Celery, Redis, background PDF parsing/indexing | Not implemented | Parsing currently runs synchronously during upload. |
| Demonstrated thousands-school scale | Not implemented | Multi-tenant fields and indexes exist, but no load test or worker architecture validates this scale. |

## Summary

The current module is a working, tenant-aware **release** for curriculum
PDF ingestion, academic weeks, grounded Scheme of Work generation, lesson-plan
generation, audited approvals, role-specific dashboards, permissions, explicit
version adoption, Scheme and lesson-plan exports, and hybrid approved-content retrieval with a deterministic keyword fallback. It does **not yet satisfy** the
master specification's automated calendar extraction, editing and
revision workflows, advanced exports, or background-processing
requirements.