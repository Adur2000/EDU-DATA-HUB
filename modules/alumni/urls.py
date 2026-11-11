from django.urls import path

from . import views

app_name = "module_alumni"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    # Alumni database
    path("alumni/", views.alumni_list, name="alumni_list"),
    path("alumni/create/", views.alumni_create, name="alumni_create"),
    path("alumni/<int:alumni_id>/", views.alumni_detail, name="alumni_detail"),
    path("alumni/<int:alumni_id>/edit/", views.alumni_edit, name="alumni_edit"),
    path("alumni/<int:alumni_id>/verify/", views.alumni_verify, name="alumni_verify"),
    # Engagement & communication
    path("engagement/", views.engagement, name="engagement"),
    path("engagement/newsletter/create/", views.newsletter_create, name="newsletter_create"),
    path("engagement/newsletter/<int:newsletter_id>/send/", views.newsletter_send, name="newsletter_send"),
    path("engagement/reunion/create/", views.reunion_create, name="reunion_create"),
    path("engagement/reunion/<int:rsvp_id>/toggle/", views.rsvp_toggle, name="rsvp_toggle"),
    path("engagement/survey/create/", views.survey_create, name="survey_create"),
    path("engagement/survey/<int:survey_id>/publish/", views.survey_publish, name="survey_publish"),
    path("engagement/survey/<int:survey_id>/submit/", views.survey_submit, name="survey_submit"),
    path("engagement/story/create/", views.story_create, name="story_create"),
    path("engagement/story/<int:story_id>/feature/", views.story_feature, name="story_feature"),
    path("engagement/job/create/", views.job_create, name="job_create"),
    path("engagement/job/<int:job_id>/toggle/", views.job_toggle, name="job_toggle"),
    # Fundraising & donations
    path("fundraising/", views.fundraising, name="fundraising"),
    path("fundraising/campaign/create/", views.campaign_create, name="campaign_create"),
    path("fundraising/donate/", views.donation_create, name="donation_create"),
    path("fundraising/donation/<int:donation_id>/confirm/", views.donation_confirm, name="donation_confirm"),
    path("fundraising/donation/<int:donation_id>/check/", views.donation_check, name="donation_check"),
    path("fundraising/donation/<int:donation_id>/receipt/", views.receipt_pdf, name="receipt_pdf"),
    path("mpesa/callback/", views.mpesa_callback, name="mpesa_callback"),
    path("fundraising/pledge/create/", views.pledge_create, name="pledge_create"),
    # Mentorship
    path("mentorship/", views.mentorship, name="mentorship"),
    path("mentorship/match/create/", views.match_create, name="match_create"),
    path("mentorship/match/<int:match_id>/status/", views.match_status, name="match_status"),
    path("mentorship/match/<int:match_id>/session/", views.session_add, name="session_add"),
    path("mentorship/match/<int:match_id>/feedback/", views.feedback_add, name="feedback_add"),
    path("mentorship/event/create/", views.career_event_create, name="career_event_create"),
    path("mentorship/referral/create/", views.referral_create, name="referral_create"),
    # Analytics & legacy
    path("analytics/", views.analytics, name="analytics"),
    path("legacy/", views.legacy, name="legacy"),
    path("legacy/add/", views.legacy_add, name="legacy_add"),
]
