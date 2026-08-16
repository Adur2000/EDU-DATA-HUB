from results.models import School

def get_school(user):
    if hasattr(user, "school"):
        return user.school
    return None