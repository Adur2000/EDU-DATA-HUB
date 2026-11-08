"""Template tag that renders the grouped EduSport navigation."""
from django import template

from modules.sports.access import is_platform_staff

from ..access import can_manage_organisation, memberships_for
from ..entitlements import entitlements_for
from ..navigation import build_navigation

register = template.Library()


@register.simple_tag(takes_context=True)
def edusport_navigation(context):
    request = context.get("request")
    organisation = context.get("organisation")
    if request is None or organisation is None:
        return []
    if not getattr(request.user, "is_authenticated", False):
        return []

    entitlements = context.get("entitlements")
    if entitlements is None:
        entitlements = getattr(request, "edusport_entitlements", None)
    if entitlements is None:
        entitlements = entitlements_for(organisation)

    membership = getattr(request, "_edusport_membership", None)
    if membership is None:
        membership = memberships_for(request.user).filter(
            organisation=organisation,
        ).first()

    return build_navigation(
        request,
        organisation,
        entitlements,
        can_manage=can_manage_organisation(request.user, organisation, membership),
        is_staff=is_platform_staff(request.user),
        membership=membership,
    )
