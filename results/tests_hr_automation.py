"""Automated payroll: statutory rules, payslip generation and finalisation."""

import os
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings

from django.test import TestCase, override_settings
from django.urls import reverse

from . import hr_payroll
from .models import (
    Contract,
    Notification,
    PayrollRecord,
    PayrollRun,
    SalaryAdvance,
    School,
    StaffRecord,
    StatutoryRule,
    User,
)


@override_settings(
    ALLOWED_HOSTS=["testserver"], SECURE_SSL_REDIRECT=False,
)
class PayrollAutomationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # xhtml2pdf only reads resources inside the project, and production
        # MEDIA_ROOT lives there too; keep the test files inside it as well.
        cls._media = tempfile.mkdtemp(dir=settings.BASE_DIR)
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.school = School.objects.create(name="Automation School", code="AUT")
        self.admin = User.objects.create_user(
            username="auto-admin", password="test-password",
            role="admin", school=self.school,
        )
        self.employee = User.objects.create_user(
            username="auto-employee", password="test-password",
            role="teacher", school=self.school, first_name="Evance",
            last_name="Otieno",
        )
        self.staff = StaffRecord.objects.create(
            school=self.school, user=self.employee, name="Evance Odhiambo Otieno",
            role="Teacher", payroll_number="EDH-00123",
        )
        Contract.objects.create(
            school=self.school, user=self.employee, start_date=date(2024, 1, 1),
            basic_salary=Decimal("50000.00"), department="Mathematics",
            job_title="Teacher",
        )
        self.client.force_login(self.admin)

    def _run(self, name="2026 November", month=11):
        return PayrollRun.objects.create(
            school=self.school, name=name,
            start_date=date(2026, month, 1),
            end_date=date(2026, month, 28),
        )

    # ── statutory rules ────────────────────────────────────────────────

    def test_newest_effective_rule_is_used_for_a_date(self):
        StatutoryRule.objects.create(
            school=self.school, effective_from=date(2025, 1, 1),
            shif_rate=Decimal("2.75"))
        newer = StatutoryRule.objects.create(
            school=self.school, effective_from=date(2026, 7, 1),
            shif_rate=Decimal("3.00"))
        self.assertEqual(
            StatutoryRule.for_period(self.school, date(2026, 8, 1)), newer)
        self.assertNotEqual(
            StatutoryRule.for_period(self.school, date(2026, 1, 1)), newer)

    def test_default_statutory_amounts_are_computed(self):
        amounts = hr_payroll.compute_statutory(Decimal("50000.00"))
        self.assertEqual(amounts["nssf"], Decimal("1080.00"))
        self.assertEqual(amounts["shif"], Decimal("1375.00"))
        self.assertEqual(amounts["housing_levy"], Decimal("750.00"))
        self.assertEqual(amounts["paye"], Decimal("7383.35"))

    def test_rule_set_drives_the_salary_structure(self):
        StatutoryRule.objects.create(
            school=self.school, effective_from=date(2026, 1, 1),
            house_allowance_rate=Decimal("10"),
            transport_allowance=Decimal("4000"),
            medical_allowance=Decimal("2000"),
        )
        run = self._run()
        hr_payroll.calculate_run(run)
        record = PayrollRecord.objects.get(
            school=self.school, user=self.employee, month=11, year=2026)
        self.assertEqual(record.house_allowance, Decimal("5000.00"))
        self.assertEqual(record.transport_allow, Decimal("4000.00"))
        self.assertEqual(record.medical_allowance, Decimal("2000.00"))
        self.assertEqual(record.gross_salary, Decimal("61000.00"))
        labels = [line["label"] for line in record.earnings_breakdown]
        self.assertIn("House Allowance", labels)
        self.assertIn("Medical Allowance", labels)

    # ── automatic calculation ─────────────────────────────────────────

    def test_creating_a_run_calculates_payslips_automatically(self):
        response = self.client.post(reverse("payroll_run_create"), {
            "name": "", "start_date": "2026-11-01", "end_date": "2026-11-30",
        })
        self.assertEqual(response.status_code, 302)
        record = PayrollRecord.objects.get(
            school=self.school, user=self.employee, month=11, year=2026)
        self.assertEqual(record.basic_salary, Decimal("50000.00"))
        self.assertEqual(record.nssf, Decimal("1080.00"))
        self.assertEqual(record.nhif, Decimal("1375.00"))
        self.assertEqual(
            record.net_salary,
            record.gross_salary - record.total_deductions)
        labels = [line["label"] for line in record.deductions_breakdown]
        for label in ("PAYE", "NSSF (Employee)", "SHIF (Employee)",
                      "Housing Levy"):
            self.assertIn(label, labels)

    def test_calculate_is_idempotent_and_recovers_an_advance_once(self):
        advance = SalaryAdvance.objects.create(
            school=self.school, user=self.employee,
            amount=Decimal("12000.00"), installments=4, status="approved")
        run = self._run()
        hr_payroll.calculate_run(run)
        hr_payroll.calculate_run(run)
        record = PayrollRecord.objects.get(
            school=self.school, user=self.employee, month=11, year=2026)
        self.assertEqual(record.sacco_loan, Decimal("3000.00"))
        advance.refresh_from_db()
        self.assertEqual(advance.repaid_amount, Decimal("3000.00"))

    def test_calculate_endpoint_rejects_a_closed_run(self):
        run = self._run()
        hr_payroll.calculate_run(run)
        run.is_closed = True
        run.save(update_fields=["is_closed"])
        response = self.client.post(
            reverse("hr_payroll_calculate"), {"run_id": run.pk}, follow=True)
        record = PayrollRecord.objects.get(school=self.school)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(record.payroll_run.finalised_at)

    # ── finalisation, PDF and verification ────────────────────────────

    def test_finalise_generates_pdfs_notifies_and_locks_the_run(self):
        run = self._run()
        hr_payroll.calculate_run(run)
        response = self.client.post(
            reverse("hr_payroll_finalise", args=[run.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertTrue(run.is_closed)
        self.assertIsNotNone(run.finalised_at)
        record = PayrollRecord.objects.get(school=self.school)
        self.assertTrue(record.payslip_pdf)
        self.assertIsNotNone(record.finalised_at)
        self.assertTrue(record.verification_code)
        self.assertTrue(record.payment_reference.startswith("MP"))
        self.assertTrue(Notification.objects.filter(
            school=self.school, message__contains="finalised").exists())

        pdf = self.client.get(reverse("payslip_pdf", args=[record.pk]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        body = b"".join(pdf.streaming_content)
        self.assertTrue(body.startswith(b"%PDF"))

        page = self.client.get(reverse("payslip_view", args=[record.pk]))
        self.assertContains(page, "Payslip")
        self.assertContains(page, record.verification_code)

    def test_scanned_payslip_verifies_publicly_with_masked_name(self):
        run = self._run()
        hr_payroll.calculate_run(run)
        hr_payroll.finalise_run(run, user=self.admin)
        record = PayrollRecord.objects.get(school=self.school)
        self.client.logout()
        page = self.client.get(
            reverse("payslip_verify", args=[record.verification_code]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Automation School")
        self.assertContains(page, "Evance O.")
        self.assertNotContains(page, "Otieno")
        self.assertEqual(
            self.client.get(
                reverse("payslip_verify", args=["DOES-NOT-EXIST"])).status_code,
            404,
        )

    def test_another_school_cannot_read_or_finalise_a_payslip(self):
        run = self._run()
        hr_payroll.calculate_run(run)
        record = PayrollRecord.objects.get(school=self.school)
        other = School.objects.create(name="Other Automation", code="OTA")
        outsider = User.objects.create_user(
            username="auto-outsider", password="x", role="admin", school=other)
        self.client.force_login(outsider)
        self.assertEqual(
            self.client.get(reverse("payslip_view", args=[record.pk])).status_code,
            404)
        self.assertEqual(
            self.client.get(reverse("payslip_pdf", args=[record.pk])).status_code,
            404)
        self.assertEqual(
            self.client.post(
                reverse("hr_payroll_finalise", args=[run.pk])).status_code, 404)

    def test_rule_set_form_adds_a_new_record_and_refuses_duplicate_date(self):
        payload = {
            "name": "Finance Act 2026", "effective_from": "2026-07-01",
            "personal_relief": "2400", "nssf_rate": "6",
            "nssf_ceiling": "18000", "shif_rate": "2.75",
            "housing_levy_rate": "1.5", "house_allowance_rate": "10",
            "transport_allowance": "0", "medical_allowance": "0",
        }
        response = self.client.post(reverse("statutory_rule_save"), payload)
        self.assertEqual(response.status_code, 302)
        rule = StatutoryRule.objects.get(school=self.school)
        self.assertEqual(rule.house_allowance_rate, Decimal("10.00"))
        self.client.post(reverse("statutory_rule_save"), payload)
        self.assertEqual(
            StatutoryRule.objects.filter(school=self.school).count(), 1)

    def test_ended_contract_is_not_offered_for_payroll_work(self):
        contract = Contract.objects.get(
            school=self.school, user=self.employee)
        contract.is_active = False
        contract.end_date = date(2026, 10, 31)
        contract.save(update_fields=["is_active", "end_date"])

        dashboard = self.client.get(reverse("hr_dashboard"))
        self.assertEqual(dashboard.context["active_contracts"], 0)
        body = dashboard.content.decode()
        self.assertIn("Ended", body)
        start = body.index('id="addPayrollModal"')
        select_start = body.index('name="staff_id"', start)
        payroll_menu = body[
            select_start:body.index("</select>", select_start)
        ]
        self.assertNotIn("Evance", payroll_menu)

        centre = self.client.get(
            reverse("hr_workspace_slug", args=["payroll-centre"]))
        cards = {
            card["label"]: card["value"]
            for card in centre.context["cards"]
        }
        self.assertEqual(cards["Eligible employees"], 0)

        runs = self.client.get(reverse("payroll_runs"))
        self.assertEqual(runs.context["staff_total"], 0)

        self.client.post(reverse("payroll_run_create"), {
            "name": "After contract end",
            "start_date": "2026-11-01", "end_date": "2026-11-30",
        })
        self.assertFalse(PayrollRecord.objects.filter(
            school=self.school, user=self.employee).exists())

    def test_expired_contract_is_not_offered_in_contract_or_payroll_dropdowns(self):
        contract = Contract.objects.get(
            school=self.school, user=self.employee)
        contract.is_active = True
        contract.end_date = date.today() - timedelta(days=7)
        contract.save(update_fields=["is_active", "end_date"])

        future_user = User.objects.create_user(
            username="auto-future", password="test-password",
            role="teacher", school=self.school, first_name="Future",
            last_name="Employee",
        )
        StaffRecord.objects.create(
            school=self.school, user=future_user, name="Future Employee",
            role="Teacher",
        )
        Contract.objects.create(
            school=self.school, user=future_user, start_date=date(2024, 1, 1),
            end_date=date.today() + timedelta(days=30),
            basic_salary=Decimal("50000.00"),
        )

        dashboard = self.client.get(reverse("hr_dashboard"))
        body = dashboard.content.decode()
        for modal_id in ("addContractModal", "addPayrollModal"):
            start = body.index(f'id="{modal_id}"')
            select_start = body.index('name="staff_id"', start)
            menu = body[select_start:body.index("</select>", select_start)]
            self.assertNotIn("Evance", menu)
            self.assertIn("Future Employee", menu)

    def test_generate_payroll_rejects_ended_contract(self):
        contract = Contract.objects.get(
            school=self.school, user=self.employee)
        contract.is_active = False
        contract.end_date = date(2026, 10, 31)
        contract.save(update_fields=["is_active", "end_date"])

        response = self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.pk, "month": "11", "year": "2026",
            "basic_salary": "50000",
        })

        self.assertEqual(response.status_code, 404)
        self.assertFalse(PayrollRecord.objects.filter(
            school=self.school, user=self.employee).exists())

    def test_generate_payroll_rejects_completed_exit(self):
        from modules.erp.models import ExitRequest

        ExitRequest.objects.create(
            school=self.school, staff=self.staff, exit_type="resignation",
            requested_exit_date=date(2026, 10, 31), reason="Left",
            status="completed",
        )
        response = self.client.post(reverse("generate_payroll"), {
            "staff_id": self.staff.pk, "month": "11", "year": "2026",
            "basic_salary": "50000",
        })

        self.assertEqual(response.status_code, 404)
        self.assertFalse(PayrollRecord.objects.filter(
            school=self.school, user=self.employee).exists())

    def test_add_contract_rejects_ended_contract(self):
        contract = Contract.objects.get(
            school=self.school, user=self.employee)
        contract.is_active = False
        contract.end_date = date(2026, 10, 31)
        contract.save(update_fields=["is_active", "end_date"])
        before = Contract.objects.count()

        response = self.client.post(reverse("add_contract"), {
            "staff_id": self.staff.pk, "contract_type": "permanent",
            "start_date": "2026-11-01", "basic_salary": "50000",
        })

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Contract.objects.count(), before)

    def test_add_contract_rejects_completed_exit(self):
        from modules.erp.models import ExitRequest

        ExitRequest.objects.create(
            school=self.school, staff=self.staff, exit_type="resignation",
            requested_exit_date=date(2026, 10, 31), reason="Left",
            status="completed",
        )
        before = Contract.objects.count()

        response = self.client.post(reverse("add_contract"), {
            "staff_id": self.staff.pk, "contract_type": "permanent",
            "start_date": "2026-11-01", "basic_salary": "50000",
        })

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Contract.objects.count(), before)

    def test_teacher_cannot_calculate_payroll(self):
        employee_client = self.client_class()
        employee_client.force_login(self.employee)
        response = employee_client.post(reverse("hr_payroll_calculate"))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PayrollRecord.objects.filter(
            school=self.school).exists())
