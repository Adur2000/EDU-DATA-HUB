"""URL configuration for the Control Tower website-management app.

Public marketing routes are served by ``website.views`` and mounted at the
project root (see srms/urls.py). Control Tower management routes are mounted
under /control-tower/ so they can never collide with school-management URLs.
"""

from django.urls import path

from . import ct_views, views

app_name = "website"

urlpatterns = [
    # ── Public marketing site ────────────────────────────────────────────
    path("", views.home, name="home"),
    path("tour/", views.tour, name="tour"),
    path("book-demo/", views.book_demo, name="book_demo"),
    path("book-demo/thanks/", views.demo_thanks, name="demo_thanks"),
    path("book-consultation/", views.book_consultation,
         name="book_consultation"),
    path("book-consultation/thanks/", views.consultation_thanks,
         name="consultation_thanks"),
    path("pricing/", views.pricing, name="pricing"),
    path("contact/", views.contact, name="contact"),
    path("contact/thanks/", views.contact_thanks, name="contact_thanks"),
    # One page per platform module (curriculum, results, finance, HR, ERP,
    # EduSport) — same CMS-backed template for every module.
    path("platform/<slug:slug>/", views.module_page, name="module_page"),
    path("privacy/", views.privacy, name="privacy"),
    path("terms/", views.terms, name="terms"),
    path("testimonial/", views.submit_testimonial,
         name="submit_testimonial"),
    path("testimonial/thanks/", views.testimonial_thanks,
         name="testimonial_thanks"),
    path("sitemap.xml", views.sitemap_xml, name="sitemap_xml"),
    path("robots.txt", views.robots_txt, name="robots_txt"),

    # ── Control Tower: Demo Management ───────────────────────────────────
    path("control-tower/demos/", ct_views.demo_list, name="ct_demo_list"),
    path(
        "control-tower/demos/<int:pk>/",
        ct_views.demo_detail,
        name="ct_demo_detail",
    ),
    path(
        "control-tower/demos/<int:pk>/update/",
        ct_views.demo_update,
        name="ct_demo_update",
    ),
    path(
        "control-tower/demos/<int:pk>/note/",
        ct_views.demo_add_note,
        name="ct_demo_note",
    ),
    path(
        "control-tower/demos/<int:pk>/convert/",
        ct_views.demo_convert,
        name="ct_demo_convert",
    ),
    path(
        "control-tower/demos/<int:pk>/grant/",
        ct_views.demo_grant_access,
        name="ct_demo_grant",
    ),
    path(
        "control-tower/demos/<int:pk>/revoke/",
        ct_views.demo_revoke_access,
        name="ct_demo_revoke",
    ),

    # ── Control Tower: Website Management (hub + reports + CMS) ──────────
    path(
        "control-tower/website/",
        ct_views.website_home,
        name="ct_home",
    ),

    # ── Control Tower: Consultation pipeline ───────────────────────────
    path(
        "control-tower/website/consultations/",
        ct_views.consultation_list,
        name="ct_consultations",
    ),
    path(
        "control-tower/website/consultations/<int:pk>/",
        ct_views.consultation_detail,
        name="ct_consultation_detail",
    ),
    path(
        "control-tower/website/consultations/<int:pk>/update/",
        ct_views.consultation_update,
        name="ct_consultation_update",
    ),
    # Backwards-compatible alias — older links/tests use ct_marketing.
    path(
        "control-tower/website/",
        ct_views.website_home,
        name="ct_marketing",
    ),
    path(
        "control-tower/website/reports/",
        ct_views.reports,
        name="ct_reports",
    ),
    path(
        "control-tower/website/reports/export/",
        ct_views.reports_export,
        name="ct_reports_export",
    ),
    path(
        "control-tower/website/sections/",
        ct_views.section_list,
        name="ct_section_list",
    ),
    path(
        "control-tower/website/sections/new/",
        ct_views.section_edit,
        name="ct_section_new",
    ),
    path(
        "control-tower/website/sections/<int:pk>/",
        ct_views.section_edit,
        name="ct_section_edit",
    ),
    path(
        "control-tower/website/sections/<int:pk>/restore/<int:revision_pk>/",
        ct_views.section_restore,
        name="ct_section_restore",
    ),

    # ── Control Tower: Pages (WordPress-style editor) ─────────────────────
    path(
        "control-tower/website/pages/<slug:key>/edit/",
        ct_views.page_edit,
        name="ct_page_edit",
    ),
    path(
        "control-tower/website/pages/<slug:key>/publish/",
        ct_views.page_publish,
        name="ct_page_publish",
    ),
    path(
        "control-tower/website/pages/<slug:key>/unpublish/",
        ct_views.page_unpublish,
        name="ct_page_unpublish",
    ),
    path("control-tower/website/faqs/", ct_views.faq_manage, name="ct_faq"),
    path(
        "control-tower/website/faqs/new/",
        ct_views.faq_manage,
        name="ct_faq_new",
    ),
    path(
        "control-tower/website/faqs/<int:pk>/",
        ct_views.faq_manage,
        name="ct_faq_edit",
    ),
    path(
        "control-tower/website/testimonials/",
        ct_views.testimonial_review,
        name="ct_testimonials",
    ),
    path(
        "control-tower/website/testimonials/<int:pk>/decide/",
        ct_views.testimonial_decide,
        name="ct_testimonial_decide",
    ),
    # ── Control Tower: messages from the public contact page ─────────────
    path(
        "control-tower/website/messages/",
        ct_views.contact_messages,
        name="ct_contact_messages",
    ),
    path(
        "control-tower/website/messages/<int:pk>/handled/",
        ct_views.contact_message_handled,
        name="ct_contact_message_handled",
    ),
    # Aliases for saving an internal note without changing handled state.
    path(
        "control-tower/website/messages/<int:pk>/note/",
        ct_views.contact_message_handled,
        name="ct_contact_message_note",
    ),
    path(
        "control-tower/website/messages/<int:pk>/internal-note/",
        ct_views.contact_message_handled,
        name="ct_contact_message_internal_note",
    ),
    path(
        "control-tower/website/messages/<int:pk>/notes/",
        ct_views.contact_message_handled,
        name="ct_contact_message_notes",
    ),

    path("control-tower/website/media/", ct_views.media_library, name="ct_media"),
    path(
        "control-tower/website/media/upload/",
        ct_views.media_upload,
        name="ct_media_upload",
    ),
    path(
        "control-tower/website/media/<int:pk>/delete/",
        ct_views.media_delete,
        name="ct_media_delete",
    ),
]
