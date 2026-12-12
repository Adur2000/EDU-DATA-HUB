"""Tests for the accommodation module.

Covers: the bed hierarchy, allocation lifecycle (occupy/vacate/unique bed),
validation (occupied bed, double allocation, maintenance), tenant isolation,
CSV download, permission gating, and dashboard analytics maths.
"""
import io

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import AuditLog, School, SchoolClass, Student
from .models import Bed, BedAllocation, BedType, Dormitory, Room

User = get_user_model()


class AccommodationTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Boarding Academy")
        self.other_school = School.objects.create(name="Rival Academy")
        self.admin = User.objects.create_superuser(
            username="acc_admin", email="a@s.test", password="x"
        )
        self.admin.school = self.school
        self.admin.save()
        self.client.force_login(self.admin)

        self.klass = SchoolClass.objects.create(
            name="Form 2", school=self.school
        )
        self.student = Student.objects.create(
            school=self.school, name="Wanjiku Mwangi",
            student_id="STU-ACC1", student_class=self.klass,
        )
        self.other_student = Student.objects.create(
            school=self.other_school, name="Outsider",
            student_id="OTH-1",
        )
        self.bed_type = BedType.objects.create(
            school=self.school, name="Bunk", description="Two-tier"
        )
        self.dorm = Dormitory.objects.create(
            school=self.school, name="Kilimanjaro Boys", gender="Boys", capacity=4,
        )
        self.room = Room.objects.create(
            dormitory=self.dorm, room_number="A-101", capacity=4,
        )
        self.bed = Bed.objects.create(
            room=self.room, bed_number="B1", bed_type=self.bed_type,
        )
        self.bed2 = Bed.objects.create(
            room=self.room, bed_number="B2", bed_type=self.bed_type,
        )


class ModelTests(AccommodationTestBase):
    def test_bed_status_property(self):
        self.assertEqual(self.bed.status, "Vacant")
        self.bed.is_under_maintenance = True
        self.assertEqual(self.bed.status, "Maintenance")
        self.bed.is_under_maintenance = False
        self.bed.is_occupied = True
        self.assertEqual(self.bed.status, "Occupied")

    def test_unique_bed_number_per_room(self):
        from django.db import IntegrityError, transaction
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Bed.objects.create(
                    room=self.room, bed_number="B1", bed_type=self.bed_type
                )

    def test_unique_dorm_name_per_school(self):
        from django.db import IntegrityError, transaction
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Dormitory.objects.create(
                    school=self.school, name="Kilimanjaro Boys"
                )
        # Same name in another school is fine.
        Dormitory.objects.create(school=self.other_school, name="Kilimanjaro Boys")


class AllocationFlowTests(AccommodationTestBase):
    def test_allocate_bed_via_modal_post(self):
        resp = self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        self.assertRedirects(
            resp, reverse("module_accommodation:bed_allocations")
        )
        alloc = BedAllocation.objects.get()
        self.assertEqual(alloc.student, self.student)
        self.assertEqual(alloc.bed, self.bed)
        self.assertEqual(alloc.allocated_by, self.admin)
        self.assertTrue(alloc.is_active)
        self.bed.refresh_from_db()
        self.assertTrue(self.bed.is_occupied)
        # Audit trail written
        self.assertTrue(
            AuditLog.objects.filter(action="Allocated bed").exists()
        )

    def test_dashboard_shows_real_numbers(self):
        self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertEqual(resp.status_code, 200)
        ctx = resp.context
        self.assertEqual(ctx["total_dorms_count"], 1)
        self.assertEqual(ctx["total_rooms_count"], 1)
        self.assertEqual(ctx["total_beds_count"], 2)
        self.assertEqual(ctx["allocated_beds_count"], 1)
        self.assertEqual(ctx["allocation_pct"], 50.0)
        self.assertContains(resp, "50.0%")

    def test_dashboard_empty_state(self):
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertContains(resp, "No records")

    def test_cannot_allocate_occupied_bed(self):
        BedAllocation.objects.create(
            school=self.school, bed=self.bed, student=self.student,
            allocated_by=self.admin,
        )
        Bed.objects.filter(pk=self.bed.pk).update(is_occupied=True)
        resp = self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        self.assertEqual(BedAllocation.objects.count(), 1)

    def test_cannot_allocate_maintenance_bed(self):
        Bed.objects.filter(pk=self.bed.pk).update(is_under_maintenance=True)
        self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        self.assertEqual(BedAllocation.objects.count(), 0)

    def test_student_cannot_hold_two_beds(self):
        self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed2.id},
        )
        self.assertEqual(BedAllocation.objects.count(), 1)
        self.bed2.refresh_from_db()
        self.assertFalse(self.bed2.is_occupied)

    def test_vacate_frees_bed(self):
        self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        alloc = BedAllocation.objects.get()
        resp = self.client.post(
            reverse("module_accommodation:vacate_bed", args=[alloc.id])
        )
        self.assertRedirects(
            resp, reverse("module_accommodation:bed_allocations")
        )
        alloc.refresh_from_db()
        self.assertFalse(alloc.is_active)
        self.assertIsNotNone(alloc.vacated_date)
        self.bed.refresh_from_db()
        self.assertFalse(self.bed.is_occupied)

    def test_tenant_isolation_on_vacate(self):
        other_admin = User.objects.create_superuser(
            username="rival_admin", email="r@s.test", password="x"
        )
        other_admin.school = self.other_school
        other_admin.save()
        alloc = BedAllocation.objects.create(
            school=self.school, bed=self.bed, student=self.student,
            allocated_by=self.admin,
        )
        Bed.objects.filter(pk=self.bed.pk).update(is_occupied=True)
        self.client.force_login(other_admin)
        resp = self.client.post(
            reverse("module_accommodation:vacate_bed", args=[alloc.id])
        )
        self.assertEqual(resp.status_code, 404)
        alloc.refresh_from_db()
        self.assertTrue(alloc.is_active)  # untouched

    def test_csv_download(self):
        self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": self.student.id, "bed": self.bed.id},
        )
        resp = self.client.get(reverse("module_accommodation:allocations_download"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv")
        body = resp.content.decode()
        self.assertIn("Wanjiku Mwangi", body)
        self.assertIn("Kilimanjaro Boys", body)
        self.assertIn("A-101", body)


class CrudPageTests(AccommodationTestBase):
    def test_dorm_crud(self):
        url = reverse("module_accommodation:dorm_list")
        resp = self.client.get(url)
        self.assertContains(resp, "Kilimanjaro Boys")
        resp = self.client.post(
            reverse("module_accommodation:dorm_add"),
            {"name": "Everest Girls", "gender": "Girls", "capacity": 6,
             "is_active": "on"},
        )
        self.assertRedirects(resp, url)
        self.assertTrue(
            Dormitory.objects.filter(school=self.school, name="Everest Girls").exists()
        )
        dorm = Dormitory.objects.get(name="Everest Girls")
        self.client.post(
            reverse("module_accommodation:dorm_edit", args=[dorm.id]),
            {"name": "Everest Girls Wing", "gender": "Girls", "capacity": 8,
             "is_active": "on"},
        )
        dorm.refresh_from_db()
        self.assertEqual(dorm.capacity, 8)
        self.client.post(reverse("module_accommodation:dorm_delete", args=[dorm.id]))
        self.assertFalse(
            Dormitory.objects.filter(pk=dorm.pk).exists()
        )

    def test_room_crud_scoped_to_school(self):
        url = reverse("module_accommodation:room_list")
        resp = self.client.get(url)
        self.assertContains(resp, "A-101")
        foreign_dorm = Dormitory.objects.create(
            school=self.other_school, name="Not Mine", capacity=2
        )
        resp = self.client.post(
            reverse("module_accommodation:room_add"),
            {"dormitory": foreign_dorm.id, "room_number": "X-1", "capacity": 2},
        )
        self.assertFalse(Room.objects.filter(room_number="X-1").exists())
        resp = self.client.post(
            reverse("module_accommodation:room_add"),
            {"dormitory": self.dorm.id, "room_number": "A-102", "capacity": 3},
        )
        self.assertTrue(
            Room.objects.filter(dormitory=self.dorm, room_number="A-102").exists()
        )

    def test_bed_crud_and_status_render(self):
        url = reverse("module_accommodation:bed_list")
        resp = self.client.get(url)
        self.assertContains(resp, "B1")
        self.assertContains(resp, "Vacant")
        resp = self.client.post(
            reverse("module_accommodation:bed_add"),
            {"room": self.room.id, "bed_number": "B3",
             "bed_type": self.bed_type.id},
        )
        self.assertTrue(Bed.objects.filter(bed_number="B3").exists())

    def test_bedtype_crud_and_protected_delete(self):
        url = reverse("module_accommodation:bedtype_list")
        resp = self.client.get(url)
        self.assertContains(resp, "Bunk")
        self.client.post(
            reverse("module_accommodation:bedtype_add"),
            {"name": "Single", "description": "One sleeper"},
        )
        t = BedType.objects.get(school=self.school, name="Single")
        self.client.post(
            reverse("module_accommodation:bedtype_edit", args=[t.id]),
            {"name": "Single Deluxe", "description": "Roomier"},
        )
        t.refresh_from_db()
        self.assertEqual(t.name, "Single Deluxe")
        # In use -> blocked (PROTECT)
        self.client.post(reverse("module_accommodation:bedtype_delete", args=[self.bed_type.id]))
        self.assertTrue(BedType.objects.filter(pk=self.bed_type.pk).exists())
        # Unused -> deletes
        self.client.post(reverse("module_accommodation:bedtype_delete", args=[t.id]))
        self.assertFalse(BedType.objects.filter(pk=t.pk).exists())

    def test_bedtype_edit_fills_the_page_form(self):
        url = reverse("module_accommodation:bedtype_list")
        resp = self.client.get(url + f"?edit={self.bed_type.id}")
        self.assertContains(
            resp, reverse("module_accommodation:bedtype_edit", args=[self.bed_type.id]))
        self.assertContains(resp, "Save changes")
        self.assertContains(resp, "Cancel")
        # A bed type of another school never fills the form.
        foreign = BedType.objects.create(
            school=self.other_school, name="Foreign")
        resp = self.client.get(url + f"?edit={foreign.id}")
        self.assertNotContains(resp, "Save changes")


class PermissionTests(AccommodationTestBase):
    def test_login_required(self):
        self.client.logout()
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)

    def test_staff_needs_permission(self):
        from results.models import StaffPermission, StaffRecord
        staff_user = User.objects.create_user(
            username="acc_staff", email="staff@boarding.test", password="x"
        )
        record = StaffRecord.objects.create(
            school=self.school, name="Matron", email="staff@boarding.test",
            phone="254700000000",
        )
        perm = StaffPermission.objects.get(staff=record)
        perm.can_access_accommodation = False
        perm.save()
        self.client.force_login(staff_user)
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        # require_perm bounces to login/dashboard with an error message
        self.assertEqual(resp.status_code, 302)

        StaffPermission.objects.update(can_access_accommodation=True)
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertEqual(resp.status_code, 200)


class DashboardLayoutTests(AccommodationTestBase):
    """The overview page: KPI strip, dorm bars, needs-attention, bed map."""

    def setUp(self):
        super().setUp()
        self.dorm2 = Dormitory.objects.create(
            school=self.school, name="Aberdare Girls", gender="Girls"
        )
        self.room2 = Room.objects.create(
            dormitory=self.dorm2, room_number="101", capacity=2
        )
        self.bed3 = Bed.objects.create(
            room=self.room2, bed_number="C1", bed_type=self.bed_type
        )
        self.bed4 = Bed.objects.create(
            room=self.room2, bed_number="C2", bed_type=self.bed_type
        )
        BedAllocation.objects.create(
            school=self.school, bed=self.bed, student=self.student,
            allocated_by=self.admin,
        )
        Bed.objects.filter(pk=self.bed.pk).update(is_occupied=True)
        Bed.objects.filter(pk=self.bed2.pk).update(is_under_maintenance=True)
        self.student.student_type = "Boarding"
        self.student.save(update_fields=["student_type"])
        self.waiting = Student.objects.create(
            school=self.school, name="Caleb Ochieng", student_id="STU-ACC2",
            student_type="Boarding",
        )

    def test_kpis_count_allocated_vacant_and_maintenance(self):
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        ctx = resp.context
        self.assertEqual(ctx["total_beds_count"], 4)
        self.assertEqual(ctx["allocated_beds_count"], 1)
        self.assertEqual(ctx["maintenance_beds_count"], 1)
        self.assertEqual(ctx["vacant_beds_count"], 2)
        self.assertEqual(ctx["total_rooms_count"], 2)
        self.assertEqual(ctx["total_dorms_count"], 2)
        self.assertEqual(ctx["allocation_pct"], 25.0)
        self.assertContains(resp, "25.0%")

    def test_needs_attention_lists_waiting_boarders_and_maintenance(self):
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        texts = [item["text"] for item in resp.context["attention"]]
        self.assertIn("1 boarder has no bed yet", texts)
        self.assertIn("1 bed is under maintenance in 1 room", texts)
        self.assertContains(resp, "Needs attention")
        self.assertContains(resp, "Allocate now")

    def test_dorm_bars_use_the_real_split(self):
        rows = self.client.get(
            reverse("module_accommodation:bed_allocations")
        ).context["dorm_rows"]
        by_name = {row["dorm"].name: row for row in rows}
        self.assertEqual(by_name["Kilimanjaro Boys"]["occupied"], 1)
        self.assertEqual(by_name["Kilimanjaro Boys"]["total"], 2)
        self.assertEqual(by_name["Kilimanjaro Boys"]["bar"], "ok")
        self.assertEqual(by_name["Aberdare Girls"]["total"], 2)

    def test_bed_map_marks_each_bed(self):
        resp = self.client.get(
            reverse("module_accommodation:bed_allocations"), {"map": self.dorm.pk}
        )
        rooms = resp.context["bed_map_rooms"]
        self.assertEqual(len(rooms), 1)
        self.assertEqual(
            [bed["status"] for bed in rooms[0]["beds"]], ["occupied", "maintenance"]
        )
        self.assertContains(resp, 'class="bed occupied"')
        self.assertContains(resp, 'class="bed maintenance"')

    def test_attention_flags_over_capacity_room_and_missing_warden(self):
        Room.objects.filter(pk=self.room2.pk).update(capacity=1)
        resp = self.client.get(reverse("module_accommodation:bed_allocations"))
        texts = [item["text"] for item in resp.context["attention"]]
        self.assertTrue(any("capacity 1" in t for t in texts))
        self.assertTrue(any("has no warden" in t for t in texts))

    def test_allocations_search_and_status_filters(self):
        url = reverse("module_accommodation:bed_allocations")
        self.assertContains(self.client.get(url, {"q": "Caleb"}), "No records")
        self.assertContains(self.client.get(url, {"q": "Wanjiku"}), "Wanjiku Mwangi")
        self.assertContains(self.client.get(url, {"status": "vacated"}), "No records")
        self.assertContains(self.client.get(url, {"status": "active"}), "Wanjiku Mwangi")

    def test_bed_allocation_tab_shows_only_the_table(self):
        body = self.client.get(
            reverse("module_accommodation:bed_allocations"), {"tab": "allocations"}
        ).content.decode()
        self.assertIn("Allocations", body)
        self.assertNotIn("Occupancy by dormitory", body)


class MoveAndSwapTests(AccommodationTestBase):
    def _allocate(self, student, bed):
        BedAllocation.objects.create(
            school=self.school, bed=bed, student=student, allocated_by=self.admin,
        )
        Bed.objects.filter(pk=bed.pk).update(is_occupied=True)
        return BedAllocation.objects.get(bed=bed, is_active=True)

    def test_move_to_a_vacant_bed(self):
        alloc = self._allocate(self.student, self.bed)
        resp = self.client.post(
            reverse("module_accommodation:move_bed", args=[alloc.pk]),
            {"bed": self.bed2.pk},
        )
        self.assertRedirects(resp, reverse("module_accommodation:bed_allocations"))
        alloc.refresh_from_db()
        self.bed.refresh_from_db()
        self.bed2.refresh_from_db()
        self.assertEqual(alloc.bed, self.bed2)
        self.assertFalse(self.bed.is_occupied)
        self.assertTrue(self.bed2.is_occupied)
        self.assertTrue(AuditLog.objects.filter(action="Moved bed").exists())

    def test_swap_two_boarders(self):
        other = Student.objects.create(
            school=self.school, name="Brian Otieno", student_id="STU-ACC3"
        )
        first = self._allocate(self.student, self.bed)
        second = self._allocate(other, self.bed2)

        resp = self.client.post(
            reverse("module_accommodation:move_bed", args=[first.pk]),
            {"bed": self.bed2.pk},
        )
        self.assertEqual(resp.status_code, 302)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.bed, self.bed2)
        self.assertEqual(second.bed, self.bed)
        self.assertTrue(first.is_active)
        self.assertTrue(second.is_active)
        self.assertEqual(
            BedAllocation.objects.filter(bed=self.bed, is_active=True).count(), 1
        )
        self.assertEqual(
            BedAllocation.objects.filter(bed=self.bed2, is_active=True).count(), 1
        )
        self.assertTrue(Bed.objects.get(pk=self.bed.pk).is_occupied)
        self.assertTrue(Bed.objects.get(pk=self.bed2.pk).is_occupied)
        self.assertTrue(AuditLog.objects.filter(action="Swapped beds").exists())

    def test_cannot_move_into_another_schools_bed(self):
        foreign_type = BedType.objects.create(school=self.other_school, name="Single")
        foreign_dorm = Dormitory.objects.create(school=self.other_school, name="Rival")
        foreign_room = Room.objects.create(dormitory=foreign_dorm, room_number="1")
        foreign_bed = Bed.objects.create(
            room=foreign_room, bed_number="X1", bed_type=foreign_type
        )
        alloc = self._allocate(self.student, self.bed)

        resp = self.client.post(
            reverse("module_accommodation:move_bed", args=[alloc.pk]),
            {"bed": foreign_bed.pk},
        )
        self.assertEqual(resp.status_code, 404)
        alloc.refresh_from_db()
        self.assertEqual(alloc.bed, self.bed)

    def test_vacated_bed_can_be_reallocated(self):
        alloc = self._allocate(self.student, self.bed)
        self.client.post(reverse("module_accommodation:vacate_bed", args=[alloc.pk]))

        newcomer = Student.objects.create(
            school=self.school, name="Amina Wanjiku", student_id="STU-ACC4"
        )
        resp = self.client.post(
            reverse("module_accommodation:allocate_bed"),
            {"student": newcomer.pk, "bed": self.bed.pk},
        )
        self.assertRedirects(resp, reverse("module_accommodation:bed_allocations"))
        self.assertTrue(
            BedAllocation.objects.filter(
                bed=self.bed, student=newcomer, is_active=True
            ).exists()
        )
        self.bed.refresh_from_db()
        self.assertTrue(self.bed.is_occupied)


class AdmissionBedTests(AccommodationTestBase):
    """Admitting a student can allocate a bed — boarders only."""

    def _admit(self, **overrides):
        payload = {
            "name": "Caleb Ochieng",
            "gender": "Male",
            "student_type": "Boarding",
            "student_class": self.klass.pk,
            "date_of_birth": "2011-04-01",
            "parent_name": "Michael Adur",
            "parent_phone": "0715100027",
        }
        payload.update(overrides)
        return self.client.post(reverse("add_student"), payload)

    def test_boarder_is_admitted_and_the_bed_is_allocated(self):
        resp = self._admit(bed=self.bed.pk)
        self.assertRedirects(resp, reverse("student_list"))

        student = Student.objects.get(name="Caleb Ochieng", school=self.school)
        self.assertEqual(student.student_type, "Boarding")

        allocation = BedAllocation.objects.get(student=student)
        self.assertEqual(allocation.bed, self.bed)
        self.assertEqual(allocation.school, self.school)
        self.assertEqual(allocation.allocated_by, self.admin)
        self.assertTrue(allocation.is_active)
        self.bed.refresh_from_db()
        self.assertTrue(self.bed.is_occupied)
        self.assertTrue(AuditLog.objects.filter(action="Allocated bed").exists())

        # And it shows up on the accommodation dashboard right away.
        dash = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertContains(dash, "Caleb Ochieng")

    def test_day_scholar_never_gets_a_bed(self):
        resp = self._admit(student_type="Day Scholar", bed=self.bed.pk)
        self.assertRedirects(resp, reverse("student_list"))
        student = Student.objects.get(name="Caleb Ochieng", school=self.school)
        self.assertEqual(student.student_type, "Day Scholar")
        self.assertFalse(BedAllocation.objects.filter(student=student).exists())
        self.bed.refresh_from_db()
        self.assertFalse(self.bed.is_occupied)

    def test_boarder_can_be_admitted_without_a_bed(self):
        resp = self._admit(bed="")
        self.assertRedirects(resp, reverse("student_list"))
        student = Student.objects.get(name="Caleb Ochieng", school=self.school)
        self.assertFalse(BedAllocation.objects.filter(student=student).exists())
        # The dashboard now flags them as waiting.
        dash = self.client.get(reverse("module_accommodation:bed_allocations"))
        self.assertIn(
            "1 boarder has no bed yet",
            [item["text"] for item in dash.context["attention"]],
        )

    def test_taken_bed_blocks_the_admission_instead_of_silently_losing_it(self):
        BedAllocation.objects.create(
            school=self.school, bed=self.bed, student=self.student,
            allocated_by=self.admin,
        )
        Bed.objects.filter(pk=self.bed.pk).update(is_occupied=True)

        resp = self._admit(bed=self.bed.pk)
        self.assertEqual(resp.status_code, 200)  # form re-rendered with the error
        self.assertFalse(
            Student.objects.filter(name="Caleb Ochieng", school=self.school).exists()
        )
        self.assertEqual(BedAllocation.objects.filter(bed=self.bed).count(), 1)

    def test_student_profile_shows_the_allocated_bed(self):
        self._admit(bed=self.bed.pk)
        student = Student.objects.get(name="Caleb Ochieng", school=self.school)
        resp = self.client.get(reverse("student_detail", args=[student.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Kilimanjaro Boys · Room A-101 · B1")

    def test_day_scholar_profile_reports_no_bed(self):
        self._admit(student_type="Day Scholar")
        student = Student.objects.get(name="Caleb Ochieng", school=self.school)
        resp = self.client.get(reverse("student_detail", args=[student.pk]))
        self.assertContains(resp, "Day scholar — no bed")

    def test_vacant_beds_are_grouped_by_dorm_for_the_picker(self):
        resp = self.client.get(reverse("add_student"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'<optgroup label="{self.dorm.name} · Boys">')
        self.assertContains(resp, f'value="{self.bed.pk}"')
        self.assertIn(self.bed, list(resp.context["vacant_beds"]))


class ReportsPageTests(AccommodationTestBase):
    def test_reports_page_renders_occupancy_tables(self):
        BedAllocation.objects.create(
            school=self.school, bed=self.bed, student=self.student,
            allocated_by=self.admin,
        )
        Bed.objects.filter(pk=self.bed.pk).update(is_occupied=True)
        self.student.student_type = "Boarding"
        self.student.save(update_fields=["student_type"])

        resp = self.client.get(reverse("module_accommodation:reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Occupancy by dormitory")
        self.assertContains(resp, "Kilimanjaro Boys")
        self.assertContains(resp, "Beds under maintenance")
        self.assertContains(resp, "Rooms over capacity")
