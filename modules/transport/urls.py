from django.urls import path
from . import views

app_name = "module_transport"

urlpatterns = [
    # Main dashboard (tabbed)
    path("", views.dashboard, name="dashboard"),

    # Full-screen live tracking operations view (Driver Tracking Mode feed)
    path("tracking/", views.tracking_dashboard, name="tracking_dashboard"),
    # Schedule-based approximate tracking (works without a GPS tracker)
    path("tracking/approximate/", views.approximate_tracking,
         name="approximate_tracking"),
    path("api/tracking-approximate/", views.api_approximate_tracking,
         name="api_approximate_tracking"),

    # Vehicle CRUD
    path("vehicles/add/", views.vehicle_add, name="vehicle_add"),
    path("vehicles/<int:pk>/edit/", views.vehicle_edit, name="vehicle_edit"),
    path("vehicles/<int:pk>/delete/", views.vehicle_delete, name="vehicle_delete"),

    # Driver CRUD
    path("drivers/add/", views.driver_add, name="driver_add"),
    path("drivers/<int:pk>/edit/", views.driver_edit, name="driver_edit"),
    path("drivers/<int:pk>/delete/", views.driver_delete, name="driver_delete"),

    # Route CRUD
    path("routes/add/", views.route_add, name="route_add"),
    path("routes/<int:pk>/edit/", views.route_edit, name="route_edit"),
    path("routes/<int:pk>/delete/", views.route_delete, name="route_delete"),

    # Stop CRUD
    path("routes/<int:route_pk>/stops/add/", views.stop_add, name="stop_add"),
    path("stops/<int:pk>/delete/", views.stop_delete, name="stop_delete"),

    # Student assignments
    path("assignments/add/", views.assignment_add, name="assignment_add"),
    path("assignments/<int:pk>/delete/", views.assignment_delete, name="assignment_delete"),
    path("assignments/<int:pk>/qr/", views.assignment_qr, name="assignment_qr"),

    # Boarding records
    path("boarding/add/", views.boarding_add, name="boarding_add"),

    # Maintenance
    path("maintenance/add/", views.maintenance_add, name="maintenance_add"),
    path("maintenance/<int:pk>/complete/", views.maintenance_complete, name="maintenance_complete"),

    # Fuel
    path("fuel/add/", views.fuel_add, name="fuel_add"),

    # Safety checklists
    path("safety/add/", views.safety_add, name="safety_add"),

    # Incidents
    path("incidents/add/", views.incident_add, name="incident_add"),
    path("incidents/<int:pk>/resolve/", views.incident_resolve, name="incident_resolve"),

    # Announcements
    path("announcements/add/", views.announcement_add, name="announcement_add"),

    # Driver Tracking Mode (driver's Android phone GPS)
    path("driver/", views.driver_tracking, name="driver_tracking"),
    path("api/driver/location/", views.api_driver_location, name="api_driver_location"),

    # Parent read-only tracking (scoped to linked children)
    path("parent/tracking/", views.parent_tracking, name="parent_tracking"),

    # GPS / live tracking API
    path("api/location/update/", views.api_update_location, name="api_update_location"),
    path("api/locations/", views.api_vehicle_locations, name="api_locations"),
    path("api/tracking-feed/", views.api_tracking_feed, name="api_tracking_feed"),
    path("api/vehicles/<int:pk>/trip/start/", views.api_trip_start, name="api_trip_start"),
    path("api/vehicles/<int:pk>/trip/end/", views.api_trip_end, name="api_trip_end"),
]
