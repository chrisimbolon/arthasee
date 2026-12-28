# =============================================================================
# === backend/apps/service/tests/test_customer_vehicle_directory.py ===
# =============================================================================
"""
12 Dec 2026 — Pelanggan & Kendaraan as one page:
  * Vehicle.brand / model_name from the vehicle list (no free text), the
    display `model` built from them, old free-text vehicles left alone;
  * GET /api/customers/directory/ — every customer with every car;
  * POST /api/customers/with-vehicle/ — customer + first car, all or nothing;
  * email on the customer serializer.
"""
from datetime import date, timedelta

from apps.authentication.models import CustomUser
from apps.inventory.models import VehicleModel
from apps.organizations.models import Organization, OrganizationMembership
from rest_framework import status
from rest_framework.test import APITestCase

from ..models import Customer, Vehicle, VehicleFieldChange


class DirectoryTestBase(APITestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Belian Motor", invoice_code="BLM")
        self.owner = CustomUser.objects.create_user(
            email="owner.directory@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role="owner", is_active=True,
        )
        self.client.force_authenticate(user=self.owner)
        self.customer = Customer.objects.create(organization=self.org, name="Abdul Pauk")

    def vehicle_body(self, **overrides):
        body = {
            "customer": str(self.customer.id), "plate_number": "BP 1234 XY",
            "manufacture_year": 2018, "brand": "TOYOTA", "model_name": "Avanza",
        }
        body.update(overrides)
        return body

    def create_vehicle(self, **overrides):
        return self.client.post("/api/vehicles/", self.vehicle_body(**overrides), format="json")


class VehicleBrandModelCreateTests(DirectoryTestBase):

    def test_display_name_is_built_from_merek_and_model(self):
        resp = self.create_vehicle()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        v = resp.data["vehicle"]
        self.assertEqual((v["brand"], v["brand_label"], v["model_name"], v["model"]),
                         ("TOYOTA", "Toyota", "Avanza", "Toyota Avanza"))
        self.assertEqual(v["vehicle_type"], "Mobil")

    def test_spelling_comes_from_the_list(self):
        resp = self.create_vehicle(brand="suzuki", model_name="  ertiga ")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data["vehicle"]["model"], "Suzuki Ertiga")

    def test_free_text_model_is_ignored_and_merek_is_required(self):
        body = self.vehicle_body(model="Mitsubising Ertiga")
        del body["brand"], body["model_name"]
        resp = self.client.post("/api/vehicles/", body, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("brand", resp.data["errors"])
        self.assertFalse(Vehicle.objects.exists())

    def test_model_is_required(self):
        resp = self.create_vehicle(model_name="")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("model_name", resp.data["errors"])

    def test_unknown_brand_or_model_is_refused(self):
        self.assertIn("brand", self.create_vehicle(brand="BMW").data["errors"])
        resp = self.create_vehicle(model_name="Avanzza")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("belum ada di daftar", str(resp.data["errors"]["model_name"][0]))

    def test_a_plate_already_registered_is_a_clear_error(self):
        self.assertEqual(self.create_vehicle().status_code, status.HTTP_201_CREATED)
        resp = self.create_vehicle(plate_number=" bp  1234 xy ")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("sudah terdaftar", str(resp.data["errors"]["plate_number"][0]))

    def test_plate_spelling_is_tidied(self):
        resp = self.create_vehicle(plate_number=" bp  77   aa ")
        self.assertEqual(resp.data["vehicle"]["plate_number"], "BP 77 AA")

    def test_a_shops_own_model_is_accepted(self):
        VehicleModel.objects.create(organization=self.org, brand="TOYOTA", name="Agya GR")
        resp = self.create_vehicle(model_name="agya gr")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data["vehicle"]["model"], "Toyota Agya GR")


class VehicleBrandModelEditTests(DirectoryTestBase):

    def setUp(self):
        super().setUp()
        # As typed before 12 Dec 2026: free text, no Merek/Model.
        self.legacy = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number="BP 2344 AS",
            manufacture_year=2018, vehicle_type="Mobil", model="Mitsubising Ertiga",
        )

    def put(self, body):
        return self.client.put(f"/api/vehicles/{self.legacy.id}/", body, format="json")

    def test_an_edit_that_leaves_merek_alone_keeps_the_old_text(self):
        self.assertEqual(self.put({"current_odometer_km": 24000}).status_code, status.HTTP_200_OK)
        self.legacy.refresh_from_db()
        self.assertEqual((self.legacy.model, self.legacy.brand), ("Mitsubising Ertiga", ""))

    def test_picking_merek_and_model_converts_it(self):
        resp = self.put({"brand": "SUZUKI", "model_name": "Ertiga"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.legacy.refresh_from_db()
        self.assertEqual(self.legacy.model, "Suzuki Ertiga")
        changes = {c.field_name: (c.old_value, c.new_value)
                   for c in VehicleFieldChange.objects.filter(vehicle=self.legacy)}
        self.assertEqual(changes["brand"], ("", "Suzuki"))
        self.assertEqual(changes["model_name"], ("", "Ertiga"))

    def test_the_edit_form_saves_without_an_stnk_date_and_can_clear_one(self):
        # 28 Dec 2026 — the form sends null for an empty STNK date.
        body = {"brand": "TOYOTA", "model_name": "Rush", "body_style": "SUV", "registration_expiry": None}
        resp = self.put(body)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["vehicle"]["body_style"], "SUV")
        self.assertFalse(VehicleFieldChange.objects.filter(field_name="registration_expiry").exists())

        self.assertEqual(self.put({"registration_expiry": "2027-03-15"}).status_code, status.HTTP_200_OK)
        self.assertEqual(self.put(body).status_code, status.HTTP_200_OK)
        self.legacy.refresh_from_db()
        self.assertIsNone(self.legacy.registration_expiry)
        self.assertEqual(
            VehicleFieldChange.objects.filter(field_name="registration_expiry", new_value="").count(), 1,
        )

    def test_a_year_that_cannot_be_right_is_refused(self):
        for year in (0, 1949, date.today().year + 2):
            with self.subTest(year=year):
                resp = self.put({"manufacture_year": year})
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("manufacture_year", resp.data["errors"])
                self.assertEqual(self.create_vehicle(manufacture_year=year).status_code, status.HTTP_400_BAD_REQUEST)
        self.legacy.refresh_from_db()
        self.assertEqual(self.legacy.manufacture_year, 2018)
        for year in (1950, date.today().year):
            self.assertEqual(self.put({"manufacture_year": year}).status_code, status.HTTP_200_OK)

    def test_a_year_not_known_yet_does_not_stop_other_edits(self):
        # A customer who registers online gets a vehicle with year 0.
        Vehicle.objects.filter(pk=self.legacy.pk).update(manufacture_year=0)
        resp = self.put({"manufacture_year": 0, "color": "Hitam"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(self.put({"manufacture_year": 2019}).status_code, status.HTTP_200_OK)
        self.assertEqual(self.put({"manufacture_year": 0}).status_code, status.HTTP_400_BAD_REQUEST)

    def test_merek_without_model_is_refused_on_an_old_vehicle(self):
        resp = self.put({"brand": "SUZUKI"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("model_name", resp.data["errors"])

    def test_model_alone_uses_the_vehicles_merek(self):
        self.put({"brand": "SUZUKI", "model_name": "Ertiga"})
        resp = self.put({"model_name": "XL7"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["vehicle"]["model"], "Suzuki XL7")

    def test_model_text_cannot_be_written_directly(self):
        self.put({"model": "Sembarang"})
        self.legacy.refresh_from_db()
        self.assertEqual(self.legacy.model, "Mitsubising Ertiga")


class CustomerDirectoryTests(DirectoryTestBase):
    URL = "/api/customers/directory/"

    def test_every_customer_with_every_car(self):
        Vehicle.objects.create(organization=self.org, customer=self.customer, plate_number="BP 2211",
                               manufacture_year=2022, vehicle_type="Mobil", brand="TOYOTA",
                               model_name="Corolla Altis", current_odometer_km=15000)
        fleet = Customer.objects.create(organization=self.org, name="PT Sinar Logistik",
                                        customer_type="INSTITUTIONAL", phone="0778-412-300")
        for plate in ["BP 8820 TA", "BP 8812 TA"]:
            Vehicle.objects.create(organization=self.org, customer=fleet, plate_number=plate,
                                   manufacture_year=2021, vehicle_type="Mobil", model="Hilux")
        Customer.objects.create(organization=self.org, name="Rina Wijaya")
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        names = [c["name"] for c in resp.data["customers"]]
        self.assertEqual(names, ["Abdul Pauk", "PT Sinar Logistik", "Rina Wijaya"])
        abdul, fleet_row, rina = resp.data["customers"]
        self.assertEqual(abdul["vehicles"][0]["model"], "Toyota Corolla Altis")
        self.assertEqual(abdul["vehicles"][0]["brand_label"], "Toyota")
        self.assertEqual([v["plate_number"] for v in fleet_row["vehicles"]], ["BP 8812 TA", "BP 8820 TA"])
        self.assertEqual(fleet_row["customer_type"], "INSTITUTIONAL")
        self.assertEqual(rina["vehicles"], [])

    def test_status_flags_match_the_vehicle(self):
        Vehicle.objects.create(organization=self.org, customer=self.customer, plate_number="BP 1",
                               manufacture_year=2020, vehicle_type="Mobil", model="X",
                               current_odometer_km=21000, last_service_odometer_km=15000,
                               registration_expiry=date.today() + timedelta(days=3))
        v = self.client.get(self.URL).data["customers"][0]["vehicles"][0]
        self.assertTrue(v["is_due_for_service"])
        self.assertTrue(v["is_registration_expiring_soon"])

    def test_other_shops_customers_never_show(self):
        other = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        Customer.objects.create(organization=other, name="Punya Orang")
        names = [c["name"] for c in self.client.get(self.URL).data["customers"]]
        self.assertEqual(names, ["Abdul Pauk"])


class CustomerWithVehicleTests(DirectoryTestBase):
    URL = "/api/customers/with-vehicle/"

    def body(self, vehicle="default", **customer):
        data = {"customer": {"name": "Budi Santoso", "phone": "0812-7788-1020", **customer}}
        data["vehicle"] = ({"plate_number": "BP 1234 XY", "manufacture_year": 2018,
                            "brand": "TOYOTA", "model_name": "Avanza", "current_odometer_km": 45000}
                           if vehicle == "default" else vehicle)
        return data

    def test_creates_both(self):
        resp = self.client.post(self.URL, self.body(email="budi@contoh.id"), format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        budi = Customer.objects.get(name="Budi Santoso")
        self.assertEqual(budi.email, "budi@contoh.id")
        self.assertEqual(budi.vehicles.get().model, "Toyota Avanza")
        self.assertEqual(resp.data["vehicle"]["plate_number"], "BP 1234 XY")

    def test_customer_alone_when_no_car_yet(self):
        resp = self.client.post(self.URL, self.body(vehicle=None), format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertIsNone(resp.data["vehicle"])
        self.assertEqual(Customer.objects.get(name="Budi Santoso").vehicles.count(), 0)

    def test_a_refused_car_leaves_no_customer_behind(self):
        Vehicle.objects.create(organization=self.org, customer=self.customer, plate_number="BP 1234 XY",
                               manufacture_year=2015, vehicle_type="Mobil", model="Lama")
        resp = self.client.post(self.URL, self.body(), format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("vehicle", resp.data["errors"])
        self.assertFalse(Customer.objects.filter(name="Budi Santoso").exists())

    def test_a_car_without_merek_is_refused_whole(self):
        vehicle = {"plate_number": "BP 9", "manufacture_year": 2018, "model": "Toyota avanza"}
        resp = self.client.post(self.URL, self.body(vehicle=vehicle), format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("brand", resp.data["errors"]["vehicle"])
        self.assertFalse(Customer.objects.filter(name="Budi Santoso").exists())

    def test_customer_errors_come_back_under_customer(self):
        resp = self.client.post(self.URL, self.body(name=""), format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("name", resp.data["errors"]["customer"])

    def test_malformed_bodies_are_refused(self):
        self.assertEqual(self.client.post(self.URL, {"vehicle": None}, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.URL, [1, 2], format="json").status_code, 400)
        bad_vehicle = self.client.post(self.URL, self.body(vehicle="x"), format="json")
        self.assertEqual(bad_vehicle.status_code, 400)

    def test_user_without_a_shop_is_refused(self):
        loner = CustomUser.objects.create_user(email="loner.dir@test.id", password="pass12345!", full_name="L")
        self.client.force_authenticate(user=loner)
        self.assertEqual(self.client.post(self.URL, self.body(), format="json").status_code, 400)


class CustomerEmailTests(DirectoryTestBase):

    def test_email_is_saved_and_its_change_recorded(self):
        resp = self.client.put(f"/api/customers/{self.customer.id}/", {"email": "abdul@contoh.id"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["customer"]["email"], "abdul@contoh.id")
        self.assertTrue(self.customer.field_changes.filter(field_name="email").exists())

    def test_invalid_email_is_refused(self):
        resp = self.client.put(f"/api/customers/{self.customer.id}/", {"email": "bukan-email"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
