"""Billing template tags: {% if_module_enabled 'transport' %}."""
from django import template

register = template.Library()


@register.tag
def if_module_enabled(parser, token):
    """Gate a block on the school's plan modules::

        {% if_module_enabled 'transport' %} ... {% endif %}

    Reads ``request.school_plan.modules`` attached by PlanLimitMiddleware;
    falls back to the user's school subscription when the middleware has not
    run (e.g. admin-rendered emails). When the module is missing the block is
    skipped and ``{% upgrade_hint %}``-style overlays can be used instead.
    """
    try:
        tag_name, module_name = token.split_contents()
    except ValueError:
        raise template.TemplateSyntaxError(
            "%r requires exactly one module name" % token.contents.split()[0])
    if not (module_name[0] == module_name[-1] and module_name[0] in ('"', "'")):
        raise template.TemplateSyntaxError(
            "%r module name must be quoted" % tag_name)
    module = module_name[1:-1]

    nodelist = parser.parse(("endif_module_enabled",))
    parser.delete_first_token()
    return ModuleEnabledNode(module, nodelist)


class ModuleEnabledNode(template.Node):
    def __init__(self, module, nodelist):
        self.module = module
        self.nodelist = nodelist

    def render(self, context):
        request = context.get("request")
        plan = context.get("school_plan") or getattr(request, "school_plan", None)
        if plan is None:
            # Resolve lazily from the user's school (one cached query at most).
            user = getattr(request, "user", None)
            school = getattr(user, "school", None)
            if school is not None:
                from results.plans import plan_for_school

                plan, _ = plan_for_school(school)
                context["school_plan"] = plan
        modules = getattr(plan, "modules", None) or []
        if not modules or self.module in modules:
            return self.nodelist.render(context)
        return ""
