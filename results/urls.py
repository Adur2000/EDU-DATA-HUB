from django.urls import path, include
from django.contrib.auth import views as auth_views
from . import views
from django.conf import settings
from django.conf.urls.static import static
from .analytics import (
    analytics_dashboard,
    analytics_export_csv,
    analytics_export_png,
    analytics_export_xlsx,
    analytics_pdf,
    analytics_preferences,
    analytics_preview,
    analytics_view_create,
    analytics_view_delete,
    analytics_view_share,
)
from .demo_views import demo_login
from .report_exports import report_export
from .finance_exports import finance_report_export
from . import grading_views
from . import academic_hub_views
from .help_reachout import save_help_reachout
from .decorators import control_tower_required
from .finance_hub import finance as finance_hub
from . import portal_views
from . import hr_feedback_views
from . import hr_workspaces
from . import hr_biometric
from . import password_reset_views
from . import password_policy
from . import portal_modules
from . import election_portal
from . import tuition_ct
from . import audit_views
from . import views_people

# URL-layer permission gates for views whose decorators could not be reached
# in the very large views module. Same rules as results.views.require_perm.
from .views import require_perm as _require_perm

views.send_message = _require_perm("can_access_communication")(views.send_message)
views.discipline_management = _require_perm("can_access_discipline")(views.discipline_management)

urlpatterns = [

    # AUTH
    path("login/", views.login_view, name="login"),
    path("change-password/", password_policy.change_password_first_login, name="change_password_first_login"),
    path("staff/dashboard/", portal_views.staff_dashboard, name="staff_dashboard"),
    path("logout/", views.logout_view, name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("register/", views.register_view, name="register"),
    path("demo-login/", demo_login, name="demo_login"),
    


    # TEACHER
    path("teacher/dashboard/", portal_views.teacher_dashboard, name="teacher_dashboard"),
    path("teacher/communication/", portal_views.teacher_communication,
         name="teacher_communication"),
    # PARENT / STUDENT PORTALS
    path("parent/dashboard/", portal_views.parent_dashboard, name="parent_dashboard"),
    path("parent/communication/", portal_views.parent_communication,
         name="parent_communication"),
    # Portal messaging: every portal except the school-admin hub can start a
    # private conversation and reply inside it.
    path("messaging/start/", portal_views.portal_message_start,
         name="portal_message_start"),
    path("messaging/<int:pk>/", portal_views.portal_conversation,
         name="portal_conversation"),
    path("student/communication/", portal_views.student_communication,
         name="student_communication"),
    path("parent/fees/", portal_views.parent_fee_statement, name="parent_fee_statement"),
    path("parent/feedback/", portal_modules.parent_feedback, name="parent_feedback"),
    path("student/dashboard/", portal_views.student_dashboard, name="student_dashboard"),
    path("portal-login/", portal_views.portal_login, name="portal_login"),

    # ---- TEACHER PORTAL MODULES (Parts 2-7, 9) ----
    path("teacher/materials/download/<str:kind>/<int:pk>/",
         portal_modules.teacher_material_download, name="teacher_material_download"),
    path("teacher/marks-entry/", portal_modules.teacher_marks_entry, name="teacher_marks_entry"),
    path("teacher/marks-results/", portal_modules.teacher_marks_results, name="teacher_marks_results"),
    path("teacher/attendance/", portal_modules.teacher_attendance, name="teacher_attendance_tabs"),
    path("teacher/attendance/self/", portal_modules.teacher_self_attendance, name="teacher_self_attendance"),
    path("teacher/attendance/students/", portal_modules.teacher_student_attendance, name="teacher_student_attendance"),
    path("teacher/profile/", portal_modules.teacher_profile, name="teacher_profile"),
    path("teacher/settings/", portal_modules.teacher_settings, name="teacher_settings"),
    path("teacher/hr-services/", portal_modules.teacher_hr_services,
         name="teacher_hr_services"),
    path("teacher/analytics/", portal_modules.teacher_analytics, name="teacher_analytics"),
    path("teacher/report-cards/", portal_modules.teacher_report_cards, name="teacher_report_cards"),
    path("teacher/report-cards/pdf/<int:student_id>/",
         portal_modules.teacher_report_card_pdf, name="teacher_report_card_pdf"),
    path("teacher/report-cards/zip/", portal_modules.teacher_report_card_zip, name="teacher_report_card_zip"),
    path("teacher/report-cards/print/", portal_modules.teacher_report_card_print, name="teacher_report_card_print"),
    path("teacher/report-cards/export/pdf/",
         portal_modules.teacher_report_cards_export_pdf,
         name="teacher_report_cards_export_pdf"),
    path("teacher/report-cards/export/xlsx/",
         portal_modules.teacher_report_cards_export_xlsx,
         name="teacher_report_cards_export_xlsx"),

    # ---- SCHOOL ADMIN MODULES (Parts 4.4, 5, 10) ----
    path("school-admin/attendance-overview/", portal_modules.admin_attendance_overview, name="admin_attendance_overview"),
    path("school-admin/marks-entry/", portal_modules.admin_marks_entry, name="admin_marks_entry"),
    path("school-admin/marks-batch/<int:batch_id>/<str:action>/",
         portal_modules.admin_marks_batch_action, name="admin_marks_batch_action"),
    path("school-admin/marks-bulk-approve/", portal_modules.admin_marks_bulk_approve, name="admin_marks_bulk_approve"),
    path("school-admin/publish-results/", portal_modules.admin_publish_results, name="admin_publish_results"),
    path("school-admin/publish-results/confirm/", portal_modules.admin_publish_confirm, name="admin_publish_confirm"),
    path("school-admin/publish-results/<int:pub_id>/notify/",
         portal_modules.admin_send_notifications, name="admin_send_notifications"),
    path("school-admin/publish-results/<int:pub_id>/retry/",
         portal_modules.admin_retry_notifications, name="admin_retry_notifications"),
    path("school-admin/publish-results/<int:pub_id>/unpublish/",
         portal_modules.admin_unpublish, name="admin_unpublish"),

    # ---- PORTAL RESULTS (Parts 11-12) ----
    path("parent/results/", portal_modules.parent_results, name="parent_results"),
    path("student/results/", portal_modules.student_results, name="student_results"),
    path("student/results/pdf/", portal_views.student_report_card_pdf,
         name="student_report_card_pdf"),
    path("student/exams/", portal_views.student_exams, name="student_exams"),
    path("student/fees/", portal_views.student_fees, name="student_fees"),
    path("student/library/", portal_views.student_library, name="student_library"),

    # ---- ROLE PORTAL ELECTIONS ----
    path("portal/elections/", election_portal.portal_elections,
         name="portal_elections"),
    path("portal/elections/<int:election_id>/",
         election_portal.portal_election_detail,
         name="portal_election_detail"),

    # ---- MODULE LOCK / UPGRADE PAGE (Part 8) ----
    path("upgrade/<str:key>/", portal_modules.module_locked, name="module_locked"),
    path("teacher/mark-attendance/", views.mark_attendance, name="mark_attendance"),
    path("teacher/add-result/", views.add_result_admin, name="add_result"),
    path("teacher/export/", views.export_results_excel, name="export_results_excel"),
    path("school-admin/upload-marks/", views.upload_marks, name="upload_marks"),
    path("school-admin/upload-marks/template/", views.download_marks_template, name="download_marks_template"),
    path("school-admin/templates/", views.school_admin_templates,
         name="school_admin_templates"),
    path("exams/create/", views.create_exam, name="create_exam"),
    path("exams/manage/", views.manage_exams, name="manage_exams"),
    path("teacher/materials/", portal_modules.teacher_materials, name="teacher_materials"),
    path("teacher/<int:teacher_id>/detail/", views_people.teacher_detail, name="teacher_detail"),
    path("receipt/pdf/<int:fee_id>/", views.download_receipt_pdf, name="download_receipt_pdf"),
    path("receipts/", views.receipt_history, name="receipt_history"),
    path("discipline/", views.discipline_management, name="discipline_management"),
    path("discipline/pdf/", views.discipline_pdf, name="discipline_pdf"),
    path(
        "discipline/update/<int:pk>/",
        views.update_discipline_status,
        name="update_discipline_status"
    ),
    path(
    "account-management/",
    views.account_management,
    name="account_management"),
path(
    "account-management/live/",
    views.school_activity_live,
    name="school_activity_live"),
path(
    "account-management/<int:user_id>/gender/",
    views.set_user_gender,
    name="set_user_gender"),

    # SCHOOL ADMIN - TEACHERS
    path("school-admin/teachers/", views.teacher_list, name="teacher_list"),
    path("school-admin/id-cards/<str:kind>/", views.id_cards, name="id_cards"),
    path("school-admin/teachers/add/", views.add_teacher, name="add_teacher"),
    path("school-admin/teachers/<int:id>/edit/", views.edit_teacher, name="edit_teacher"),
    path("school-admin/teachers/<int:teacher_id>/delete/", views.delete_teacher, name="delete_teacher"),
    path("school-admin/dashboard/", views.dashboard, name="school_admin_dashboard"),
    path("school-admin/teacher-workload/", views.admin_teacher_workload_page, name="admin_teacher_workload"),
    path("school-admin/attendance/weekly/", views.admin_weekly_attendance_page, name="admin_weekly_attendance"),
    path("school-admin/staff/permissions/", views.admin_staff_permissions_page, name="admin_staff_permissions"),
    path("school-admin/activity-log/", views.admin_activity_log, name="admin_activity_log"),
    path("academic-hub/", academic_hub_views.academic_hub, name="academic_hub"),
    # NOTE: "attendance/" belongs to views.attendance (the register). A
    # duplicate "attendance/" -> mark_attendance entry used to shadow it, so
    # /attendance/ served the teacher marking screen and the register was
    # unreachable. Teacher marking lives at "teacher/mark-attendance/".
    path("update-teacher-permissions/<int:teacher_id>/", views_people.update_teacher_permissions, name="update_teacher_permissions"),
    path("school-admin/export/", views.export_selection_page, name="export_selection_page"),
    path("update-teacher-permissions/", views.bulk_update_teacher_permissions, name="bulk_update_teacher_permissions"),
    path("bulk-update-staff-permissions/", views.bulk_update_staff_permissions, name="bulk_update_staff_permissions"),
    path("fees/report/", views.fee_report, name="fee_report"),
    path("receipt/<int:pk>/pdf/", views.generate_receipt_pdf, name="generate_receipt_pdf"),
    path("exams/history/", views.exam_history, name="exam_history"),
    path("teachers/history/", views.teacher_history, name="teacher_history"),
    path("fee-defaulters/pdf/", views.fee_defaulters_pdf, name="fee_defaulters_pdf"),
    path("elections/", views.election_list, name="election_list"),
    path("elections/create/", views.create_election, name="create_election"),
    path("elections/<int:election_id>/results/", views.election_results, name="election_results"),
    path("elections/<int:election_id>/", views.election_detail, name="election_detail"),
    path("elections/<int:election_id>/people/", views.election_people, name="election_people"),
    path("elections/<int:election_id>/class-reps/", views.election_class_reps,
         name="election_class_reps"),
    path("elections/<int:election_id>/monitor/", views.election_monitor,
         name="election_monitor"),
    path("elections/<int:election_id>/candidates/create/", views.create_candidate, name="create_candidate"),
    path("attendance/list/", views.attendance_list, name="attendance_list"),
    path("attendance/list/export/excel/", views.attendance_list_excel, name="attendance_list_excel"),
    path("attendance/list/export/pdf/", views.attendance_list_pdf, name="attendance_list_pdf"),
    path("attendance/report/", views.attendance_report, name="attendance_report"),
    path("results/summary/", views.upload_summary, name="upload_summary"),
    path("results/summary/<int:pk>/file/", views.upload_history_file,
         name="upload_history_file"),
    path("add-fee/", views.add_fee, name="add_fee"),
    path("send-message/", views.send_message, name="send_message"),
    path("notifications/", views.notifications, name="notifications"),
    path("teacher/login/", views.teacher_login, name="teacher_login"),
    path("teacher/logout/", views.teacher_logout, name="teacher_logout"),
    path("teacher/off-duty/", views.apply_off_duty, name="apply_off_duty"),
    path("teacher-attendance/", views.teacher_attendance_report, name="teacher_attendance"),
    path("teacher-attendance/export-pdf/", views.export_teacher_attendance_pdf, name="export_teacher_attendance_pdf"),
    path("admin_attendance_report/", views.admin_attendance_report, name="admin_attendance_report"),
    path("ceo/send-message/", views.ceo_send_message, name="ceo_send_message"),
    path("receipt/<int:fee_id>/", views.generate_receipt, name="generate_receipt"),
    path("upload-material/", views.upload_material, name="upload_material"),
path("upload-material/<int:pk>/file/", views.download_material,
     name="download_material"),
    path("school/<int:school_id>/dashboard/", views.school_dashboard, name="school_dashboard"),
    path("ceo-dashboard/", views.dashboard, name="ceo_dashboard"),
    path("subscription-expired/", views.subscription_expired, name="subscription_expired"),
    path("saas-control/", views.saas_control_center, name="saas_control_center"),
    path("saas/trial/<int:school_id>/", views.activate_trial, name="activate_trial"),
    path("saas/extend/<int:school_id>/<int:days>/", views.extend_access, name="extend_access"),
    path("saas/paid/<int:school_id>/", views.activate_paid_plan, name="activate_paid_plan"),
    path("report/school/<int:school_id>/pdf/", views.download_school_report, name="school_pdf_report"),
    path("ceo-report/", views.ceo_pdf_report, name="ceo_pdf_report"),
    path("ceo-report/pdf/", views.ceo_executive_pdf, name="ceo_executive_pdf"),
    path("ceo/suspend/<int:school_id>/", views.suspend_school, name="suspend_school"),
    path("ceo/activate/<int:school_id>/", views.activate_school, name="activate_school"),
    path("ceo/logout-all/<int:school_id>/", views.force_logout_all, name="force_logout_all"),
    path("ceo/school/add/", views.add_school, name="add_school"),
    # Control Tower — school groups (multi-campus customers). A group owns one
    # plan and one payment; its schools are unlocked together.
    path("ceo/groups/", views.ct_groups, name="ct_groups"),
    path("ceo/groups/<int:group_id>/", views.ct_group_detail,
         name="ct_group_detail"),
    path("group/", views.group_console, name="group_console"),
    path("group/students/", views.group_students, name="group_students"),
    path("group/students/<int:pk>/transfer/", views.group_student_transfer,
         name="group_student_transfer"),
    path("group/transfers/", views.group_transfers, name="group_transfers"),
    path("group/transfers/download/<str:fmt>/", views.group_transfers_download,
         name="group_transfers_download"),
    path("group/transfers/<int:pk>/letter/", views.group_transfer_letter,
         name="group_transfer_letter"),
    path("group/staff/", views.group_staff, name="group_staff"),
    path("group/attendance/", views.group_attendance, name="group_attendance"),
    path("group/admission-form-links/", views.group_admission_links,
         name="group_admission_links"),
    path("group/campuses/", views.group_campuses, name="group_campuses"),
    path("group/analytics/", views.group_analytics, name="group_analytics"),
    path("group/analytics/preview/", views.group_analytics_preview,
         name="group_analytics_preview"),
    path("group/analytics/preferences/", views.group_analytics_preferences,
         name="group_analytics_preferences"),
    path("group/analytics/views/new/", views.group_analytics_view_create,
         name="group_analytics_view_create"),
    path("group/analytics/views/share/", views.group_analytics_view_share,
         name="group_analytics_view_share"),
    path("group/analytics/views/delete/", views.group_analytics_view_delete,
         name="group_analytics_view_delete"),
    path("group/analytics/export/pdf/", views.group_analytics_export_pdf,
         name="group_analytics_export_pdf"),
    path("group/analytics/export/xlsx/", views.group_analytics_export_xlsx,
         name="group_analytics_export_xlsx"),
    path("group/analytics/export/csv/", views.group_analytics_export_csv,
         name="group_analytics_export_csv"),
    path("group/exam-results/", views.group_exam_results,
         name="group_exam_results"),
    path("group/academics/", views.group_academics, name="group_academics"),
    path("group/joint-exams/", views.group_joint_exams, name="group_joint_exams"),
    path("group/joint-exams/<int:pk>/", views.group_joint_exam_detail,
         name="group_joint_exam_detail"),
    path("group/joint-exams/<int:pk>/action/<str:action>/",
         views.group_joint_exam_action, name="group_joint_exam_action"),
    path("group/joint-exams/<int:pk>/export/<str:kind>/<str:fmt>/",
         views.group_joint_exam_export, name="group_joint_exam_export"),
    path("group/finance/", views.group_finance, name="group_finance"),
    path("group/store/", views.group_store, name="group_store"),
    path("group/kitchen/", views.group_kitchen, name="group_kitchen"),
    path("group/reports/", views.group_reports, name="group_reports"),
    path("group/reports/export/<str:report_key>/<str:fmt>/",
         views.group_report_export, name="group_report_export"),
    path("group/members/", views.group_members, name="group_members"),
    path("group/audit/", views.group_audit, name="group_audit"),
    path("group/campus/<int:school_id>/", views.group_campus_switch,
         name="group_campus_switch"),
    path("ceo/school/<int:school_id>/features/", views.school_feature_access, name="school_feature_access"),
    path("ceo/school-control/", views.ceo_school_control, name="ceo_school_control"),
    path("ceo/school-control/<int:school_id>/", views.ceo_school_control, name="ceo_school_control"),
    # Control Tower — Tuition Management administration (platform owner)
    path("ceo/tuition/", control_tower_required(tuition_ct.ct_tuition_home),
         name="ct_tuition"),
    path("ceo/tuition/<int:school_id>/",
         control_tower_required(tuition_ct.ct_tuition_detail),
         name="ct_tuition_detail"),
    path("ceo/tuition/<int:school_id>/entitlement/",
         control_tower_required(tuition_ct.ct_tuition_entitlement),
         name="ct_tuition_entitlement"),
    path("ceo/tuition/<int:school_id>/feature/",
         control_tower_required(tuition_ct.ct_tuition_feature),
         name="ct_tuition_feature"),
    path("ceo/tuition/<int:school_id>/branding/",
         control_tower_required(tuition_ct.ct_tuition_branding),
         name="ct_tuition_branding"),
    path("ceo/users/add/", views.add_user, name="add_user"),
    path("ceo/users/", views.user_list, name="user_list"),
    path("ceo/school/<int:school_id>/features/", views.school_feature_access, name="school_feature_access"),
    path("ceo/users/<int:user_id>/edit/", views.edit_user, name="edit_user"),
    path("ceo/users/<int:user_id>/delete/", views.delete_user, name="delete_user"),
    path('overview/', views.overview, name='overview'),
    path('schools/', views.schools, name='schools'),
    path('schools/groups/<int:group_id>/users/', views.ct_group_users,
         name='ct_group_users'),
    path('schools/users/<int:user_id>/', views.ct_user_detail,
         name='ct_user_detail'),
    path('students/', views.students, name='students'),
    path('teachers/', views.teachers, name='teachers'),
    path('academics/', views.academics, name='academics'),
    path('finance/', control_tower_required(finance_hub), name='finance'),
    path("attendance/", views.attendance, name="attendance"),
    path('examinations/', views.examinations, name='examinations'),
    path('communication/', views.communication, name='communication'),
    path('communication/toggle-important/<int:pk>/', views.toggle_important, name='toggle_important'),
    path('communication/mark-read/<int:pk>/', views.mark_read, name='mark_read'),
    path('communication/delete/<int:pk>/', views.delete_message, name='delete_message'),
    path('reports/', views.reports, name='reports'),
    path('settings/', views.settings, name='settings'),
    path('settings/help-reachout/', save_help_reachout, name='save_help_reachout'),
    path('activity-log/', views.activity_log, name='activity_log'),
    path('activity-log/live/', views.activity_log_live, name='activity_log_live'),
    path('audit/', audit_views.audit_overview, name='audit_overview'),
    path('audit/school/<int:school_id>/csv/', audit_views.audit_school_csv,
         name='audit_school_csv'),
    path('audit/school/<int:school_id>/', audit_views.audit_school_detail,
         name='audit_school_detail'),
    path('audit/user/<int:user_id>/', audit_views.audit_user_timeline,
         name='audit_user_timeline'),
    path('help-support/', views.help_support, name='help_support'),
    path("reports/", views.reports, name="reports"),
    path("reports/export/pdf/", views.export_pdf, name="export_pdf"),
    path("reports/export/excel/", views.export_excel, name="export_excel"),
    path("reports/export/<str:report_key>/<str:fmt>/", report_export, name="report_export"),
    path("reports/ai-summary/", views.ai_summary, name="ai_summary"),
    path("reports/report-forms/", views.report_forms, name="report_forms"),
    path("reports/academic/", views.academic_reports, name="academic_reports"),
    path("reports/finance/", views.finance_reports, name="finance_reports"),
    path("reports/attendance/", views.attendance_reports, name="attendance_reports"),
    path("edit-profile/", views.edit_profile, name="edit_profile"),
    path("profile/avatar/", views.my_avatar, name="my_avatar"),
    path("profile/avatar/<int:pk>/", views.user_avatar, name="user_avatar"),
    path("download-weekly-overview/", views.download_weekly_overview, name="download_weekly_overview"),
    path('defaulters/', views.defaulters_view, name='defaulters'),
    path('defaulters/pdf/', views.defaulters_pdf, name='export_defaulters_pdf'),
    path("fee/success/<int:pk>/", views.fee_success, name="fee_success"),
    path("generate-invoice/", views.generate_invoice, name="generate_invoice"),
    path("save-permissions/", views.save_permissions, name="save_permissions"),
    path("receipt/<int:fee_id>/pdf/", views.generate_receipt_pdf, name="generate_receipt_pdf"),
    path('no-school/', views.no_school, name='no_school'),
    path('subjects/', views.subject_list, name='subject_list'),
    path('subjects/add/', views.add_subject, name='add_subject'),
    path("store/", views.store_dashboard, name="store_dashboard"),
    path("store/export/pdf/", views.export_store_pdf, name="export_store_pdf"),
    path("store/add/", views.add_store_item, name="add_store_item"),
    path("store/adjust/", views.store_adjustment, name="store_adjustment"),
    path("store/stock-issues/", views.store_stock_issues, name="store_stock_issues"),
    path("tuition/", include("results.tuition_urls")),
    path(
        "delete/<int:item_id>/",
        views.delete_store_item,
        name="delete_store_item"
    ),
    path(
    "store/edit/<int:item_id>/",
    views.edit_store_item,
    name="edit_store_item"),
    path(
        "invoice/pdf/<int:invoice_id>/",
        views.generate_invoice_pdf,
        name="generate_invoice_pdf"),
    path(
    "approve-all/<int:class_id>/",
    views.approve_all_class,
    name="approve_all_class"),
    path(
    "add-fee/",
    views.add_fee,
    name="add_fee"),
    path(
    "student-statement/<int:student_id>/",
    views.student_statement,
    name="student_statement"),
    path(
    "income-analytics/",
    views.income_analytics,
    name="income_analytics"),
    path(
    "generate-invoice/",
    views.generate_invoice,
    name="generate_invoice"),
    path(
    "income-analytics/",
    views.income_analytics,
    name="income_analytics"),
    path(
    "ledger/",
    views.ledger_view,
    name="ledger_view"),
    path(
    "daily-collections/",
    views.daily_collections,
    name="daily_collections"),
    path(
    "payment-methods/",
    views.payment_methods,
    name="payment_methods"),
    path(
    "export-finance-pdf/",
    views.export_finance_pdf,
    name="export_finance_pdf"),
    path(
    "export-finance-excel/",
    views.export_finance_excel,
    name="export_finance_excel"),
    path(
    "fee-structure/",
    views.fee_structure_view,
    name="fee_structure"),
    path('fee-structure/pdf/', views.fee_structure_pdf, name='fee_structure_pdf'),
    path("results/approve/<int:pk>/", views.approve_result, name="approve_result"),
    path("results/reject/<int:pk>/", views.reject_result, name="reject_result"),
    path("results/approvals/", views.approval_dashboard, name="approval_dashboard"),
    path("results/approvals/<int:pk>/edit/", views.edit_approval, name="edit_approval"),
    path("results/approvals/<int:pk>/delete/", views.delete_approval, name="delete_approval"),
    path("add-purchase/", views.add_purchase, name="add_purchase"),
    path("add-consumption/", views.add_consumption, name="add_consumption"),
    path('analytics/', analytics_dashboard, name='analytics_dashboard'),
    path('analytics/preferences/', analytics_preferences, name='analytics_preferences'),
    path('analytics/preview/', analytics_preview, name='analytics_preview'),
    path('analytics/views/new/', analytics_view_create, name='analytics_view_create'),
    path('analytics/views/share/', analytics_view_share, name='analytics_view_share'),
    path('analytics/views/delete/', analytics_view_delete, name='analytics_view_delete'),
    path('analytics/export/pdf/', analytics_pdf, name='analytics_pdf'),
    path('analytics/export/xlsx/', analytics_export_xlsx, name='analytics_export_xlsx'),
    path('analytics/export/csv/', analytics_export_csv, name='analytics_export_csv'),
    path('analytics/export/png/', analytics_export_png, name='analytics_export_png'),


    
    path(
    "ceo/school/<int:school_id>/teachers/add/",
    views.add_teacher,
    name="ceo_add_teacher"),
    path(
    "ceo/school/<int:school_id>/fees/add/",
    views.add_fee,
    name="ceo_add_fee"),
    path(
    "ceo/school/<int:school_id>/students/add/",
    views.add_student,
    name="ceo_add_student"),
    path(
    "ceo/school/<int:school_id>/results/upload/",
    views.add_result,
    name="upload_results"),
    path(
    "ceo/school/<int:school_id>/exams/add/",
    views.add_exam,
    name="ceo_add_exam"),
    # RESULTS (REUSE EXISTING VIEW)
    path(
    "ceo/school/<int:school_id>/results/upload/",
    views.add_result,
    name="upload_results"),
    

  
    













    # STUDENTS
    path("school-admin/students/", views.student_list, name="student_list"),
    path("school-admin/students/add/", views.add_student, name="add_student"),
    path("school-admin/students/id-format/", views.student_id_format,
         name="student_id_format"),
    path("school-admin/students/<int:student_id>/edit/", views.edit_student, name="edit_student"),
    path("school-admin/students/<int:student_id>/delete/", views.delete_student, name="delete_student"),
    path("students/<int:pk>/", views.student_detail, name="student_detail"),
    path("school-admin/classes/add/", views.add_class, name="add_class"),
    path("school-admin/classes/", views.class_list, name="class_list"),
    path("classes/edit/<int:pk>/", views.edit_class, name="edit_class"),
    path("classes/", views.class_dashboard, name="class_dashboard"),
    path('streams/', views.stream_list, name='stream_list'),
    path('streams/add/', views.add_stream, name='add_stream'),
    path("students/pdf/", views.download_students_pdf, name="download_students_pdf"),
    path("subjects/delete/<int:id>/", views.delete_subject, name="delete_subject"),
    path("streams/delete/<int:id>/", views.delete_stream, name="delete_stream"),
    path("timetable/grid/", views.timetable_grid, name="timetable_grid"),
    path("timetable/breaks/", views.edit_timetable_breaks, name="edit_timetable_breaks"),
    path("timetable/move/", views.move_timetable, name="move_timetable"),
    path("timetable/add/", views.add_timetable, name="add_timetable"),
    path("timetable/auto/", views.auto_schedule, name="auto_schedule"),
    path("timeslots/", views.timeslot_list, name="timeslot_list"),
    path("timeslots/add/", views.add_timeslot, name="add_timeslot"),
    path("timeslots/<int:id>/edit/", views.edit_timeslot, name="edit_timeslot"),
    path("timeslots/<int:id>/delete/", views.delete_timeslot, name="delete_timeslot"),
    path("timetable/list/", views.timetable_list, name="timetable_list"),
    path("timetable/edit/<int:id>/", views.edit_timetable, name="edit_timetable"),
    path("timetable/download/master/", views.download_master_timetable, name="download_master_timetable"),
    path("timetable/download/class/", views.download_class_timetable, name="download_class_timetable"),
    path("timetable/download/teacher/", views.download_teacher_timetable, name="download_teacher_timetable"),




    # EXAMS
    path("school-admin/exams/", views.exam_list, name="exam_list"),
    path("school-admin/exams/add/", views.add_exam, name="add_exam"),
    path("school-admin/exams/<int:exam_id>/edit/", views.edit_exam, name="edit_exam"),
    path("school-admin/exams/<int:exam_id>/delete/", views.delete_exam, name="delete_exam"),
    path("school-admin/exams/<int:exam_id>/toggle-active/", views.toggle_exam_active, name="toggle_exam_active"),
    path("calendar/", views.school_calendar_view, name="school_calendar"),
    path("calendar/events/", views.calendar_events, name="calendar_events"),
    path("calendar/add/", views.add_event, name="add_event"),
    path("calendar/<int:event_id>/", views.event_detail, name="event_detail"),
    path("calendar/<int:event_id>/edit/", views.edit_event, name="edit_event"),
    path("calendar/<int:event_id>/delete/", views.delete_event, name="delete_event"),




    # RESULTS
    path("school-admin/results/", views.result_list, name="result_list"),
    path("teacher/add-result/", views.add_result_admin, name="add_result"),
    path("school-admin/results/<int:result_id>/edit/", views.edit_result, name="edit_result"),
    path("school-admin/results/<int:result_id>/delete/", views.delete_result, name="delete_result"),


    # EXPORT
    path("school-admin/export-excel/", views.export_results_excel, name="export_results_excel"),
    path("school-admin/export-pdf/", views.export_results_pdf, name="export_results_pdf"),

    # REPORT
    path("student/report/", views.student_report, name="student_report"),

    # REPORT CARDS — bulk printing (same report design as the individual one)
    path("report-cards/students/", views.report_cards_bulk_students,
         name="report_cards_bulk_students"),
    path("report-cards/print/", views.report_cards_bulk_print,
         name="report_cards_bulk_print"),
    path("report-cards/pdf/", views.report_cards_bulk_pdf,
         name="report_cards_bulk_pdf"),
    path("report-cards/export/pdf/", views.report_cards_export_pdf,
         name="report_cards_export_pdf"),
    path("report-cards/export/xlsx/", views.report_cards_export_xlsx,
         name="report_cards_export_xlsx"),



    # API
    path(
        "api/users/reset-password/<int:user_id>/",
        views.api_reset_user_password,
        name="api_reset_user_password",
    ),

    # ── MODULE 2: ACCOUNTING & CASHBOOK ─────────────────────────────────
    # The legacy /accounting/ page (Account & Cashbook) is merged into the
    # Accountant Dashboard — the central finance hub. The URL/name is kept
    # so old links and the accounting CRUD redirects land on the hub.
    path("accounting/",                          views.accountant_dashboard, name="accounting_dashboard"),
    path("accountant/",                          views.accountant_dashboard, name="accountant_dashboard"),
    path("accountant/reports/<str:key>/<str:fmt>/", finance_report_export,
         name="finance_report_export"),
    path("accounting/expense/add/",              views.add_expense,          name="add_expense"),
    path("accounting/expense/<int:pk>/delete/",  views.delete_expense,       name="delete_expense"),
    path("accounting/bank/add/",                 views.add_bank_account,     name="add_bank_account"),
    path("accounting/cashbook/add/",             views.add_cashbook_entry,   name="add_cashbook_entry"),
    path("accounting/budget/add/",               views.add_budget,           name="add_budget"),
    path("accounting/budget/<int:pk>/approve/",  views.approve_budget,       name="approve_budget"),

    # ── MODULE 1: ASSET MANAGEMENT ──────────────────────────────────────
    path("assets/",                              views.asset_dashboard,      name="asset_dashboard"),
    path("assets/add/",                          views.add_asset,            name="add_asset"),
    path("assets/<int:pk>/edit/",               views.edit_asset,           name="edit_asset"),
    path("assets/<int:pk>/delete/",             views.delete_asset,         name="delete_asset"),
    path("assets/<int:pk>/assign/",             views.assign_asset,         name="assign_asset"),
    path("assets/<int:pk>/return/",             views.return_asset,         name="return_asset"),
    path("assets/<int:pk>/maintenance/add/",    views.add_maintenance,      name="add_maintenance"),
    path("maintenance/<int:pk>/complete/",      views.complete_maintenance, name="complete_maintenance"),

    # ── MODULE 1: HR & PAYROLL ───────────────────────────────────────────
    # Single-page workspace: /hr/workspace/<slug>/ is a real URL per tab, so
    # bookmarks and refresh work; the shell swaps only the central panel.
    path("hr/workspace/",                        hr_workspaces.hr_workspace, name="hr_workspace"),
    # Must sit above the <slug> route, or "leave-policy" is read as a tab.
    path("hr/workspace/leave-policy/",           hr_workspaces.hr_leave_policy, name="hr_leave_policy"),
    path("hr/workspace/<slug:slug>/",            hr_workspaces.hr_workspace, name="hr_workspace_slug"),
    path("hr/",                                  views.hr_dashboard,         name="hr_dashboard"),
    path("hr/payroll-number/<int:staff_id>/",     views.hr_set_payroll_number, name="hr_set_payroll_number"),
    # Exit requests (moved out of ERP & Operations > People): the register is
    # the HR workspace; these three endpoints do its writes.
    path("hr/exits/add/",                        views.hr_exit_add,          name="hr_exit_add"),
    path("hr/exits/<int:pk>/approve/",           views.hr_exit_approve,      name="hr_exit_approve"),
    path("hr/exits/<int:pk>/complete/",          views.hr_exit_complete,     name="hr_exit_complete"),
    path("hr/performance-reviews/",              views.hr_performance_reviews, name="hr_performance_reviews"),
    path("hr/performance-reviews/add/",          views.hr_review_add,        name="hr_review_add"),
    path("hr/performance-reviews/<int:pk>/edit/", views.hr_review_edit,      name="hr_review_edit"),
    path("hr/performance-reviews/<int:pk>/delete/", views.hr_review_delete,  name="hr_review_delete"),
    path("hr/contract/add/",                     views.add_contract,         name="add_contract"),
    path("hr/leave/add/",                        views.add_leave_request,    name="add_leave_request"),
    path("hr/leave/<int:pk>/approve/",           views.approve_leave,        name="approve_leave"),
    path("hr/leave/<int:pk>/reject/",            views.reject_leave,         name="reject_leave"),
    path("hr/payroll/generate/",                 views.generate_payroll,     name="generate_payroll"),
    path("hr/payroll/calculate/",                views.hr_payroll_calculate, name="hr_payroll_calculate"),
    path("hr/payroll/<int:pk>/payslip/",         views.payslip_view,         name="payslip_view"),
    path("hr/payroll/<int:pk>/payslip/pdf/",     views.payslip_pdf,          name="payslip_pdf"),
    path("hr/payroll/<int:pk>/mark-paid/",       views.mark_payroll_paid,    name="mark_payroll_paid"),
    path("hr/payslip/verify/",                   views.payslip_verify_redirect, name="payslip_verify_redirect"),
    path("hr/payslip/verify/<str:code>/",        views.payslip_verify,       name="payslip_verify"),
    path("hr/statutory-rules/add/",              views.statutory_rule_save,  name="statutory_rule_save"),

    # ── MODULE 1b: ADVANCED PAYROLL (sidebar UI) ─────────────────────────
    path("hr/payroll-runs/",                     views.payroll_runs,         name="payroll_runs"),
    path("hr/payroll-runs/add/",                 views.payroll_run_create,   name="payroll_run_create"),
    path("hr/payroll-runs/<int:pk>/",            views.payroll_run_detail,   name="payroll_run_detail"),
    path("hr/payroll-runs/<int:pk>/edit/",       views.payroll_run_edit,     name="payroll_run_edit"),
    path("hr/payroll-runs/<int:pk>/delete/",     views.payroll_run_delete,   name="payroll_run_delete"),
    path("hr/payroll-runs/<int:pk>/close/",      views.payroll_run_close,    name="payroll_run_close"),
    path("hr/payroll-runs/<int:pk>/finalise/",   views.hr_payroll_finalise,  name="hr_payroll_finalise"),
    path("hr/payroll/reports/",                  views.payroll_reports,      name="payroll_reports"),
    path("hr/advances/add/",                     views.salary_advance_add,   name="salary_advance_add"),
    path("hr/advances/<int:pk>/decide/",         views.salary_advance_decide, name="salary_advance_decide"),
    path("hr/departments/add/",                  views.department_add,       name="department_add"),
    path("hr/departments/<int:pk>/delete/",      views.department_delete,    name="department_delete"),    path("hr/biometric/",                        hr_biometric.biometric_dashboard, name="hr_biometric"),
    path("hr/biometric/pdf/",                    hr_biometric.biometric_pdf,       name="hr_biometric_pdf"),
    path("hr/biometric/template.csv",            hr_biometric.biometric_csv_template, name="biometric_csv_template"),
    path("hr/biometric/import/",                 views.biometric_import,          name="biometric_import"),

    # ── MODULE 1c: SUGGESTIONS & FEEDBACK (teacher/parent → HR inbox) ───
    path("hr/feedback/",                 hr_feedback_views.hr_feedback_inbox,
         name="hr_feedback_inbox"),
    path("hr/feedback/settings/",        hr_feedback_views.hr_feedback_settings,
         name="hr_feedback_settings"),
    path("hr/feedback/<int:pk>/",        hr_feedback_views.hr_feedback_detail,
         name="hr_feedback_detail"),
    path("hr/feedback/<int:pk>/update/", hr_feedback_views.hr_feedback_update,
         name="hr_feedback_update"),
    path("hr/feedback/<int:pk>/attachment/",
         hr_feedback_views.hr_feedback_attachment,
         name="hr_feedback_attachment"),

    # ── STAFF MANAGEMENT ──────────────────────────────────────────
    path("staff/",                          views.staff_management, name="staff_management"),
    path("teachers-and-staff/",             views.teachers_and_staff, name="teachers_and_staff"),
    path("staff/<int:pk>/edit/",            views.edit_staff,       name="edit_staff"),
    path("staff/<int:pk>/delete/",          views.delete_staff,     name="delete_staff"),

    path("import/data/", views.data_import, name="data_import"),
    path("import/template/<str:data_type>/", views.data_import_template, name="data_import_template"),
    # Control Tower → Templates (onboarding .xlsx files, generated on download
    # from IMPORT_FORMATS so nothing is stored and headers stay in sync).
    path("control-tower/templates/", views.ct_templates, name="ct_templates"),

    # ── GRADING ENGINE (configurable, multi-school) ──────────────
    path("grading/",                              grading_views.grading_home,             name="grading_home"),
    path("grading/create/",                       grading_views.grading_create,           name="grading_create"),
    path("grading/rules/",                        grading_views.grading_rules_view,       name="grading_rules_view"),
    path("grading/template/<int:pk>/",            grading_views.grading_template_edit,    name="grading_template_edit"),
    path("grading/template/<int:system_pk>/rules/add/",    grading_views.grading_template_rule_add,    name="grading_template_rule_add"),
    path("grading/template/<int:system_pk>/rules/<int:rule_pk>/edit/",   grading_views.grading_template_rule_edit,   name="grading_template_rule_edit"),
    path("grading/template/<int:system_pk>/rules/<int:rule_pk>/delete/", grading_views.grading_template_rule_delete, name="grading_template_rule_delete"),
    path("grading/template/<int:system_pk>/meta/",       grading_views.grading_template_meta,    name="grading_template_meta"),
    path("grading/system/<int:pk>/",              grading_views.grading_detail,           name="grading_detail"),
    path("grading/system/<int:pk>/edit/",         grading_views.grading_edit,             name="grading_edit"),
    path("grading/system/<int:pk>/activate/",     grading_views.grading_activate,         name="grading_activate"),
    path("grading/system/<int:pk>/archive/",      grading_views.grading_archive,          name="grading_archive"),
    path("grading/system/<int:pk>/new-version/",  grading_views.grading_new_version,      name="grading_new_version"),
    path("grading/use-template/<int:pk>/",        grading_views.grading_use_template,     name="grading_use_template"),
    path("grading/system/<int:system_pk>/rules/add/",    grading_views.grading_rule_add,    name="grading_rule_add"),
    path("grading/system/<int:system_pk>/rules/<int:rule_pk>/edit/",   grading_views.grading_rule_edit,   name="grading_rule_edit"),
    path("grading/system/<int:system_pk>/rules/<int:rule_pk>/delete/", grading_views.grading_rule_delete, name="grading_rule_delete"),

    # PASSWORD RESET (portal self-service: students, parents, staff)
    path("portal/forgot-password/", password_reset_views.PortalPasswordResetView.as_view(), name="password_reset"),
    path("portal/forgot-password/sent/", password_reset_views.PortalPasswordResetDoneView.as_view(), name="password_reset_done"),
    path("portal/reset-password/<uidb64>/<token>/", password_reset_views.PortalPasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("portal/reset-password/done/", password_reset_views.PortalPasswordResetCompleteView.as_view(), name="password_reset_complete"),
]
# NOTE: media is served exclusively by srms.urls.protected_media (access-
# controlled); the old open "+ static(MEDIA_URL, …)" append is gone.



