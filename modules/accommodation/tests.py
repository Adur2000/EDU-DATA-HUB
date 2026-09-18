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
