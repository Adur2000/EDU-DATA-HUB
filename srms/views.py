from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required

def home(request):
    return render(request, "home.html")

@login_required
def redirect_after_login(request):
    # Send teachers straight to their dashboard
    return redirect("teacher_dashboard")