from django.contrib.auth.models import Group, Permission
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django.utils import timezone
from datetime import timedelta

from django.contrib.auth import get_user_model

from .models import (
    User, School, Student, Teacher, Notification,
    SchoolSubscription, UserProfile, Attendance,
    Result, ResultApproval, SchoolAdmin
)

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
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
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
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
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
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    if created:
        UserProfile.objects.create(user=instance, role="student")  # default role

@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    if hasattr(instance, "userprofile"):
        instance.userprofile.save()


@receiver(post_save, sender=Attendance)
def notify_admins_on_change(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects
    Notification.objects.create(
        school=instance.student.school,
        actor=instance.updated_by,  # teacher/admin who made the change
        message=f"Attendance updated for {instance.student.name} on {instance.date}"
    )

from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Result, ResultApproval


@receiver(post_save, sender=Result)
def create_result_approval(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects

    if created:

        # prevent duplicates
        approval_exists = ResultApproval.objects.filter(
            result=instance
        ).exists()

        if not approval_exists:

            # get submitted_by safely
            submitted_by = None

            # if Result model has submitted_by
            if hasattr(instance, "submitted_by"):
                submitted_by = instance.submitted_by

            # create only if submitted_by exists
            if submitted_by:

                ResultApproval.objects.create(
                    result=instance,
                    submitted_by=submitted_by,
                    status="pending"
                )


                
from .models import SchoolAdmin

@receiver(post_save, sender=User)
def create_school_admin(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): no side effects

    if created and instance.role == "admin":

        # Try to get school from user
        school = getattr(instance, "school", None)

        # fallback (safe but not ideal)
        if not school:
            school = School.objects.first()

        # avoid duplicates
        if school:
            SchoolAdmin.objects.get_or_create(
                user=instance,
                defaults={"school": school}
            )


def deduct_stock(item, qty):
    if item.quantity < qty:
        raise ValueError("Insufficient stock")

    item.quantity -= qty
    item.save()

# =========================================================================
# UNIFIED AUDIT: permission & access-control changes (raw-guarded)
# =========================================================================
from .models import ModulePermission, SchoolFeatureAccess, SchoolControl


def _audit_access(model, instance, created, label, school, user):
    try:
        from .audit import log_event, EVENT_TYPE_PERMISSION
        log_event(
            user, school,
            f"{label} {'granted/updated' if not created else 'created'}",
            action_type=EVENT_TYPE_PERMISSION,
            module="settings",
            model_name=model,
            object_id=instance.pk,
            details=str(instance)[:200],
        )
    except Exception:
        pass


@receiver(post_save, sender=ModulePermission)
def audit_module_permission(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return
    _audit_access("ModulePermission", instance, created,
                  f"User permission for {instance.user}",
                  getattr(instance.user, "school", None), instance.user)


@receiver(post_save, sender=SchoolFeatureAccess)
def audit_school_feature_access(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return
    # instance has no direct actor; log as system with the school attached.
    _audit_access("SchoolFeatureAccess", instance, created,
                  f"School module access matrix for {instance.school}",
                  instance.school, None)


@receiver(post_save, sender=SchoolControl)
def audit_school_control(sender, instance, created, **kwargs):
    if kwargs.get("raw"):
        return
    status = "suspended" if getattr(instance, "is_suspended", False) else "active"
    _audit_access("SchoolControl", instance, created,
                  f"School control status: {status}",
                  instance.school, None)

