"""Draughts takes the place of Morabaraba.

The board game in FunZone is now draughts (checkers), so the game key changes
from "chess" to "draughts". Old Morabaraba games keep their result for the
history but an unfinished one has nothing to draw, so it is cancelled.
"""
from django.db import migrations, models


def chess_to_draughts(apps, schema_editor):
    Match = apps.get_model("funzone", "Match")
    Match.objects.filter(game="chess", status__in=("pending", "active")).update(
        game="draughts", status="cancelled", result="game removed")
    Match.objects.filter(game="chess").update(game="draughts")


def draughts_to_chess(apps, schema_editor):
    Match.objects_update = None  # no reverse: the old game cannot be played


class Migration(migrations.Migration):

    dependencies = [
        ("funzone", "0003_matchmessage"),
    ]

    operations = [
        migrations.AlterField(
            model_name="match",
            name="game",
            field=models.CharField(
                choices=[
                    ("draughts", "Draughts"),
                    ("connect4", "Connect Four"),
                    ("quiz", "Staff Quiz Duel"),
                    ("word", "Daily Word"),
                ],
                max_length=20,
            ),
        ),
        migrations.RunPython(chess_to_draughts, draughts_to_chess),
    ]
