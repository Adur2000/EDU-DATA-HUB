from django.urls import path
from . import views

app_name = "module_sports"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    # Teams
    path("teams/", views.teams, name="teams"),
    path("team/<int:team_id>/", views.team_detail, name="team_detail"),
    # Matches
    path("matches/", views.matches, name="matches"),
    path("match/<int:match_id>/", views.match_detail, name="match_detail"),
    # Clubs
    path("clubs/", views.clubs, name="clubs"),
    path("club/<int:club_id>/", views.club_detail, name="club_detail"),
    # Events calendar
    path("events/", views.events, name="events"),
    path("event/<int:event_id>/", views.event_detail, name="event_detail"),
    # Tournaments
    path("tournaments/", views.tournaments, name="tournaments"),
    path("tournament/<int:tournament_id>/", views.tournament_detail, name="tournament_detail"),
    # Resources
    path("equipment/", views.equipment, name="equipment"),
    path("facilities/", views.facilities, name="facilities"),
    # Scouting
    path("scouting/", views.scouting, name="scouting"),
    # Student & parent views
    path("student/", views.student_view, name="student_view"),
    path("parent/", views.parent_view, name="parent_view"),
    # Reports & certificates
    path("reports/", views.reports, name="reports"),
    path("reports/participation.xlsx", views.participation_excel, name="participation_excel"),
    path("reports/certificate/issue/", views.issue_certificate, name="issue_certificate"),
    path("certificate/<int:certificate_id>/pdf/", views.certificate_pdf, name="certificate_pdf"),
]
