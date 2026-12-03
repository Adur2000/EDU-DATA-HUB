"""Copy for the per-module platform pages (``/platform/<slug>/``).

Each entry is the built-in default content for one module page. The page is
still CMS-controlled: hero heading, hero text and SEO come from the matching
``SitePage`` (key ``module_<slug>``) when it is published, so the team can
rewrite the opening without a deploy. Everything below the hero is written
against the module code in ``modules/`` — no capability is listed here unless
the product actually implements it.
"""

MODULES = {
    "curriculum": {
        "slug": "curriculum",
        "name": "Curriculum Intelligence",
        "eyebrow": "Curriculum Intelligence",
        "title": "Your syllabus, turned into a term of teaching",
        "lead": (
            "Upload the curriculum your school follows and EduData Hub turns it "
            "into schemes of work, lesson plans and a week-by-week record of "
            "what was actually taught — so coverage is a fact, not an estimate."
        ),
        "ctas": [
            ("Book a demo", "/book-demo/"),
            ("Take the product tour", "/tour/"),
        ],
        "proof": [
            ("Any curriculum", "Upload the official document once and adopt it for your school — more than one curriculum can run side by side."),
            ("Term by term", "Schemes are built against your own academic calendar, with lessons per week and per-week overrides."),
            ("Lesson by lesson", "Every planned lesson carries its own delivery state, from planned through taught, reflected and assessed."),
        ],
        "capabilities": [
            {
                "icon": "📚",
                "title": "The curriculum library",
                "body": (
                    "Store the official curriculum as structured sections, not a "
                    "PDF in a folder. Versions are kept, so a syllabus change is a "
                    "new version rather than a lost record."
                ),
            },
            {
                "icon": "🗓️",
                "title": "Your academic calendar",
                "body": (
                    "Terms and teaching weeks come from the calendar you run, so "
                    "every scheme counts real instructional weeks — including the "
                    "ones a school closes for exams or half-term."
                ),
            },
            {
                "icon": "🧩",
                "title": "Schemes of work",
                "body": (
                    "Generate a scheme by grade, subject, term and year, set how "
                    "many lessons each week carries, and override single weeks "
                    "without rebuilding the whole scheme."
                ),
            },
            {
                "icon": "📝",
                "title": "Lesson plans",
                "body": (
                    "Each entry in a scheme becomes a plan with objectives, key "
                    "inquiry, activities, differentiation, resources and "
                    "assessment — written once and reused by the next teacher."
                ),
            },
            {
                "icon": "✅",
                "title": "Review before it is used",
                "body": (
                    "Schemes and plans move through draft, submitted, approved or "
                    "rejected, so a head of department signs off what teachers are "
                    "asked to teach."
                ),
            },
            {
                "icon": "📈",
                "title": "Coverage you can prove",
                "body": (
                    "Delivered lessons, reflections and teaching records roll up "
                    "into coverage per class, subject and term — the report a "
                    "supervisor actually asks for."
                ),
            },
        ],
        "workflow": [
            ("Upload the curriculum",
             "Add the official document, structure it into levels, learning areas and sections, and adopt it for your school."),
            ("Set the calendar",
             "Terms and teaching weeks are defined once; everything planned afterwards counts against them."),
            ("Build schemes and plans",
             "Generate schemes per grade and subject, then let teachers work through the lesson plans inside the scheme."),
            ("Teach, reflect, report",
             "Mark each lesson delivered, record the reflection, and coverage updates itself — ready for supervision."),
        ],
        "roles": [
            ("Heads and deputies",
             "See coverage across every grade and subject without collecting schemes in a folder at the end of term."),
            ("Heads of department",
             "Review and approve schemes and plans, and see where a subject is running behind the calendar."),
            ("Teachers",
             "Open the week, find the plan and the resources already attached to it, then record what happened."),
        ],
        "connections": [
            ("Results & report cards",
             "Coverage and delivered lessons sit beside the marks they produced, so a result can be read against the teaching behind it."),
            ("Attendance",
             "A register and a lesson delivery are the same school day, recorded once from the same class list."),
            ("Timetable",
             "Plans are attached to the lessons on the timetable, which is where a teacher actually meets them."),
        ],
        "faqs": [
            ("Does it only support one curriculum?",
             "No. A curriculum is uploaded and adopted per school, and a school can adopt more than one — useful for schools running a national syllabus alongside an international one."),
            ("Can teachers change a scheme?",
             "Yes, within the workflow. A school can work from a published scheme, copy it, and edit their own version; changes go through draft and approval rather than silently replacing the agreed plan."),
            ("What happens when the syllabus changes?",
             "A curriculum is versioned. You upload the new version and adopt it going forward, while the term that was taught on the old version keeps its record."),
            ("Does it need anything installed?",
             "No. It runs in the browser, on the same platform as results, finance and the rest of the school's records."),
        ],
        "seo_title": "Curriculum Intelligence — schemes of work, lesson plans and coverage",
        "seo_description": (
            "Turn your official curriculum into schemes of work, lesson plans and "
            "provable coverage per class and term, on one platform with results, "
            "attendance and finance."
        ),
    },
}

#: Order the module pages appear in on the site.
MODULE_ORDER = ("curriculum",)


def get_module(slug):
    return MODULES.get(slug)


def all_modules():
    return [MODULES[slug] for slug in MODULE_ORDER if slug in MODULES]
