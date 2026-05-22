from django.contrib.auth.models import Group, Permission
from django.db.models.signals import post_save,post_delete
from django.dispatch import receiver
from .models import User, School,Student, Teacher, Notification,SchoolSubscription
from datetime import timedelta
from django.utils import timezone
from django.contrib.auth import get_user_model
from .models import UserProfile
from .models import Attendance, Notification

def setup_school_admin_group():
    school_admin_group, created = Group.objects.get_or_create(name="School Admin")

    allowed_permissions = [
        "add_teacher", "change_teacher", "delete_teacher",
        "add_subject", "change_subject", "delete_subject",
        "add_exam", "change_exam", "delete_exam",
        "add_student", "change_student", "delete_student",
        "add_result", "change_result", "delete_result",
    ]

    for codename in allowed_permissions:
        try:
            perm = Permission.objects.get(codename=codename)
            school_admin_group.permissions.add(perm)
        except Permission.DoesNotExist:
            print(f"Permission {codename} not found")




@receiver(post_save, sender=Student)
def log_student_change(sender, instance, created, **kwargs):
    action = "added" if created else "updated"

    actor = getattr(instance, "modified_by", None)

    if not actor:
        actor = User.objects.filter(role="admin").first()

    Notification.objects.create(
        actor=actor,
        school=instance.school,
        message=f"Student {instance.name} was {action}"
    )

@receiver(post_delete, sender=Student)
def log_student_delete(sender, instance, **kwargs):

    actor = getattr(instance, "modified_by", None)

    if not actor:
        actor = User.objects.filter(role="admin").first()

    Notification.objects.create(
        actor=actor,
        school=instance.school,
        message=f"Student {instance.name} was deleted"
    )

 

@receiver(post_save, sender=School)
def create_school_subscription(sender, instance, created, **kwargs):
    if created:
        # default = 1 month FREE TRIAL
        SchoolSubscription.objects.create(
            school=instance,
            plan_type="trial",
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=30),
            is_active=True
        )  

 

User = get_user_model()

@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(user=instance, role="student")  # default role

@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    if hasattr(instance, "userprofile"):
        instance.userprofile.save()


@receiver(post_save, sender=Attendance)
def notify_admins_on_change(sender, instance, created, **kwargs):
    Notification.objects.create(
        school=instance.student.school,
        actor=instance.updated_by,  # teacher/admin who made the change
        message=f"Attendance updated for {instance.student.name} on {instance.date}"
    )
