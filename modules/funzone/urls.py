from django.urls import path

from . import views

app_name = "funzone"

urlpatterns = [
    path("", views.home, name="home"),
    path("challenge/", views.challenge, name="challenge"),
    path("challenge/send/", views.send_challenge, name="send_challenge"),
    path("invitations/", views.invitations, name="invitations"),
    path("invitation/<int:pk>/<str:action>/", views.answer_invitation,
         name="answer_invitation"),
    path("word/", views.daily_word, name="daily_word"),
    path("play/bot/<str:game>/", views.play_bot, name="play_bot"),
    path("play/<int:pk>/", views.play, name="play"),
    path("play/<int:pk>/move/", views.move, name="move"),
    path("play/<int:pk>/resign/", views.resign, name="resign"),
    path("play/<int:pk>/draw/", views.draw, name="draw"),
    path("play/<int:pk>/draw/<str:answer>/", views.draw_answer,
         name="draw_answer"),
    path("play/<int:pk>/rematch/", views.rematch, name="rematch"),
    path("play/<int:pk>/chat/", views.chat, name="chat"),
    path("play/<int:pk>/panel/", views.panel, name="panel"),
    path("play/<int:pk>/state/", views.state, name="state"),
    path("leaderboard/", views.leaderboard, name="leaderboard"),
]
