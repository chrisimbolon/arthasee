# =============================================================================
# === backend/apps/inventory/tests/test_fitment.py ===
# =============================================================================
"""
12 Dec 2026 — part fitment ("Cocok untuk kendaraan"): vehicle_catalog.py,
fitment.py, PartFitment / VehicleModel, PUT /api/parts/<id>/fitments/,
GET /api/vehicle-catalog/, POST /api/vehicle-catalog/models/, and the
fitment shown on Penerimaan Barang lines.
"""
from types import SimpleNamespace

from apps.authentication.models import CustomUser
from apps.organizations.models import Organization, OrganizationMembership
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from .. import fitment, vehicle_catalog
from ..models import Part, PartFieldChange, PartFitment, VehicleModel


class VehicleCatalogTests(SimpleTestCase):

    def test_every_brand_has_a_model_list(self):
        self.assertEqual(set(vehicle_catalog.MODELS), set(vehicle_catalog.BRANDS))

    def test_mades_own_examples_are_listed(self):
        for model in ["Yaris", "Avanza", "Rush", "Innova"]:
            with self.subTest(model=model):
                self.assertIn(model, vehicle_catalog.MODELS["TOYOTA"])

    def test_no_brand_lists_a_model_twice(self):
        for brand, models in vehicle_catalog.MODELS.items():
            normalised = [vehicle_catalog.normalise_model_name(m) for m in models]
            self.assertEqual(len(normalised), len(set(normalised)), brand)

    def test_the_five_original_brands_are_still_there(self):
        for code, _ in Part.VehicleBrand.choices:
            self.assertIn(code, vehicle_catalog.BRANDS)

    def test_model_names_match_loosely(self):
        self.assertEqual(vehicle_catalog.catalog_model("TOYOTA", "  innova   ZENIX "), "Innova Zenix")
        self.assertIsNone(vehicle_catalog.catalog_model("TOYOTA", "Avanzza"))


class FitmentLabelTests(SimpleTestCase):

    def test_labels(self):
        cases = [
            (("TOYOTA", "Avanza", 2012, 2021), "Toyota Avanza 2012–2021"),
            (("TOYOTA", "Rush", 2018, None), "Toyota Rush 2018–"),
            (("TOYOTA", "Rush", None, 2015), "Toyota Rush –2015"),
            (("TOYOTA", "Yaris", 2014, 2014), "Toyota Yaris 2014"),
            (("TOYOTA", "Innova", None, None), "Toyota Innova"),
            (("DAIHATSU", "", None, None), "Daihatsu (semua model)"),
            (("HONDA", "", 2010, None), "Honda (semua model) 2010–"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(fitment.fitment_label(*args), expected)


class FitmentAPITestBase(APITestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor Fitment", invoice_code="AMF")
        self.owner = CustomUser.objects.create_user(
            email="owner.fitment@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role="owner", is_active=True,
        )
        self.client.force_authenticate(user=self.owner)
        self.part = Part.objects.create(organization=self.org, name="Kanvas Rem Depan", unit="set")

    def put(self, rows, part=None):
        part = part or self.part
        return self.client.put(f"/api/parts/{part.id}/fitments/", {"fitments": rows}, format="json")

    def labels(self, part=None):
        part = part or self.part
        part.refresh_from_db()
        return [r["label"] for r in fitment.effective_fitments(part)]


class ReplaceFitmentsTests(FitmentAPITestBase):

    def test_mades_example_saves_and_reads_back(self):
        resp = self.put([
            {"brand": "TOYOTA", "model": "Avanza", "year_from": 2012, "year_to": 2021},
            {"brand": "TOYOTA", "model": "Rush", "year_from": 2018, "year_to": None},
            {"brand": "DAIHATSU", "model": "Xenia", "year_from": "2012", "year_to": "2021"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(
            [r["label"] for r in resp.data["part"]["fitments"]],
            ["Daihatsu Xenia 2012–2021", "Toyota Avanza 2012–2021", "Toyota Rush 2018–"],
        )
        self.assertEqual(PartFitment.objects.filter(part=self.part).count(), 3)

    def test_model_spelling_is_taken_from_the_list(self):
        self.put([{"brand": "toyota", "model": " avanza ", "year_from": None, "year_to": None}])
        self.assertEqual(PartFitment.objects.get(part=self.part).model, "Avanza")
        self.assertEqual(PartFitment.objects.get(part=self.part).brand, "TOYOTA")

    def test_whole_brand_when_model_is_blank(self):
        self.put([{"brand": "HONDA", "model": ""}])
        self.assertEqual(self.labels(), ["Honda (semua model)"])

    def test_duplicates_are_dropped(self):
        self.put([
            {"brand": "TOYOTA", "model": "Avanza", "year_from": 2012, "year_to": 2021},
            {"brand": "TOYOTA", "model": "AVANZA", "year_from": 2012, "year_to": 2021},
        ])
        self.assertEqual(PartFitment.objects.filter(part=self.part).count(), 1)

    def test_saving_replaces_the_old_rows(self):
        self.put([{"brand": "TOYOTA", "model": "Avanza"}])
        self.put([{"brand": "TOYOTA", "model": "Innova"}])
        self.assertEqual(self.labels(), ["Toyota Innova"])

    def test_empty_list_clears_fitment(self):
        self.put([{"brand": "TOYOTA", "model": "Avanza"}])
        self.assertEqual(self.put([]).status_code, status.HTTP_200_OK)
        self.assertEqual(self.labels(), [])

    def test_every_problem_is_reported_and_nothing_is_saved(self):
        self.put([{"brand": "TOYOTA", "model": "Avanza"}])
        resp = self.put([
            {"brand": "", "model": ""},
            {"brand": "TOYOTA", "model": "Avanzza"},
            {"brand": "TOYOTA", "model": "Rush", "year_from": 2021, "year_to": 2012},
            {"brand": "TOYOTA", "model": "Rush", "year_from": 1890},
            {"brand": "TOYOTA", "model": "Rush", "year_to": "abc"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        messages = resp.data["errors"]["fitments"]
        self.assertEqual(len(messages), 5, messages)
        for row_no, message in enumerate(messages, start=1):
            self.assertTrue(message.startswith(f"Baris {row_no}:"), message)
        self.assertEqual(self.labels(), ["Toyota Avanza"])   # untouched

    def test_missing_list_is_refused(self):
        resp = self.client.put(f"/api/parts/{self.part.id}/fitments/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_bare_list_body_is_refused_not_a_crash(self):
        resp = self.client.put(f"/api/parts/{self.part.id}/fitments/", [{"brand": "TOYOTA"}], format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_next_year_is_accepted_the_year_after_is_not(self):
        nxt = fitment.latest_year()
        self.assertEqual(self.put([{"brand": "TOYOTA", "model": "Veloz", "year_from": nxt}]).status_code, 200)
        self.assertEqual(self.put([{"brand": "TOYOTA", "model": "Veloz", "year_from": nxt + 1}]).status_code, 400)

    def test_fluids_take_no_fitment(self):
        oli = Part.objects.create(organization=self.org, name="Oli", item_type=Part.ItemType.FLUID)
        resp = self.put([{"brand": "TOYOTA", "model": "Avanza"}], part=oli)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.put([], part=oli).status_code, status.HTTP_200_OK)

    def test_another_shops_part_is_not_found(self):
        other = Organization.objects.create(name="Bengkel Lain F", invoice_code="BLF")
        theirs = Part.objects.create(organization=other, name="Punya Orang")
        self.assertEqual(self.put([], part=theirs).status_code, status.HTTP_404_NOT_FOUND)

    def test_change_is_recorded_once_in_riwayat_perubahan(self):
        self.put([{"brand": "TOYOTA", "model": "Avanza", "year_from": 2012, "year_to": 2021}])
        self.put([{"brand": "TOYOTA", "model": "Avanza", "year_from": 2012, "year_to": 2021}])   # no change
        changes = PartFieldChange.objects.filter(part=self.part, field_name="fitments")
        self.assertEqual(changes.count(), 1)
        self.assertEqual(changes.get().field_label, "Cocok untuk Kendaraan")
        self.assertEqual(changes.get().new_value, "Toyota Avanza 2012–2021")

    def test_year_order_is_also_guarded_by_the_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PartFitment.objects.create(organization=self.org, part=self.part, brand="TOYOTA",
                                       model="Avanza", year_from=2021, year_to=2012)


class LegacyVehicleBrandTests(FitmentAPITestBase):
    """The old single Merk Kendaraan folds into fitment without a data migration."""

    def setUp(self):
        super().setUp()
        self.part.vehicle_brand = Part.VehicleBrand.TOYOTA
        self.part.save(update_fields=["vehicle_brand"])

    def test_shows_as_one_brand_wide_row(self):
        rows = fitment.effective_fitments(self.part)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["label"], rows[0]["legacy"], rows[0]["id"]), ("Toyota (semua model)", True, None))

    def test_first_save_converts_it_and_clears_the_old_field(self):
        self.put([{"brand": "TOYOTA", "model": "Avanza"}])
        self.part.refresh_from_db()
        self.assertEqual(self.part.vehicle_brand, "")
        self.assertEqual(self.labels(), ["Toyota Avanza"])
        change = PartFieldChange.objects.get(part=self.part, field_name="fitments")
        self.assertEqual((change.old_value, change.new_value), ("Toyota (semua model)", "Toyota Avanza"))

    def test_saving_the_same_brand_wide_row_converts_silently(self):
        self.put([{"brand": "TOYOTA", "model": ""}])
        self.part.refresh_from_db()
        self.assertEqual(self.part.vehicle_brand, "")
        self.assertEqual(self.labels(), ["Toyota (semua model)"])
        self.assertFalse(PartFieldChange.objects.filter(part=self.part, field_name="fitments").exists())

    def test_parts_list_carries_the_legacy_row(self):
        resp = self.client.get("/api/parts/")
        row = next(r for r in resp.data["results"] if r["name"] == "Kanvas Rem Depan")
        self.assertEqual(row["fitments"][0]["label"], "Toyota (semua model)")


class BecomingAFluidTests(FitmentAPITestBase):

    def test_fitment_is_dropped_and_recorded(self):
        self.put([{"brand": "TOYOTA", "model": "Avanza"}])
        resp = self.client.put(f"/api/parts/{self.part.id}/", {"item_type": "FLUID"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["part"]["fitments"], [])
        self.assertFalse(PartFitment.objects.filter(part=self.part).exists())
        dropped = PartFieldChange.objects.get(part=self.part, field_name="fitments", new_value="")
        self.assertEqual(dropped.old_value, "Toyota Avanza")


class VehicleCatalogAPITests(FitmentAPITestBase):

    def test_catalog_lists_brands_models_and_years(self):
        resp = self.client.get("/api/vehicle-catalog/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        toyota = next(b for b in resp.data["brands"] if b["code"] == "TOYOTA")
        self.assertIn("Avanza", toyota["models"])
        self.assertEqual(resp.data["earliest_year"], vehicle_catalog.EARLIEST_YEAR)
        self.assertEqual(resp.data["latest_year"], fitment.latest_year())

    def test_model_baru_is_added_for_this_shop_only(self):
        resp = self.client.post("/api/vehicle-catalog/models/", {"brand": "TOYOTA", "name": " Agya  GR "}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["name"], "Agya GR")
        toyota = next(b for b in self.client.get("/api/vehicle-catalog/").data["brands"] if b["code"] == "TOYOTA")
        self.assertIn("Agya GR", toyota["models"])
        self.assertEqual(toyota["shop_models"], ["Agya GR"])
        # ...and is now accepted on a fitment row
        self.assertEqual(self.put([{"brand": "TOYOTA", "model": "agya gr"}]).status_code, status.HTTP_200_OK)
        self.assertEqual(PartFitment.objects.get(part=self.part).model, "Agya GR")
        # another shop does not see it
        other = Organization.objects.create(name="Bengkel Lain C", invoice_code="BLC")
        self.assertNotIn("Agya GR", next(b for b in fitment.catalog_for(other) if b["code"] == "TOYOTA")["models"])

    def test_adding_a_model_twice_or_one_already_listed_creates_nothing(self):
        self.client.post("/api/vehicle-catalog/models/", {"brand": "TOYOTA", "name": "Agya GR"}, format="json")
        again = self.client.post("/api/vehicle-catalog/models/", {"brand": "TOYOTA", "name": "AGYA gr"}, format="json")
        self.assertEqual((again.status_code, again.data["created"], again.data["name"]), (200, False, "Agya GR"))
        listed = self.client.post("/api/vehicle-catalog/models/", {"brand": "TOYOTA", "name": "avanza"}, format="json")
        self.assertEqual((listed.status_code, listed.data["name"]), (200, "Avanza"))
        self.assertEqual(VehicleModel.objects.filter(organization=self.org).count(), 1)

    def test_bad_input_is_refused(self):
        for body in ({"brand": "TOYOTA", "name": "  "}, {"brand": "BMW", "name": "X5"}, {"brand": "TOYOTA", "name": "x" * 61}):
            with self.subTest(body=body):
                resp = self.client.post("/api/vehicle-catalog/models/", body, format="json")
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class GoodsReceivedLineFitmentTests(TestCase):
    """Penerimaan Barang shows each received part's current fitment."""

    def test_line_serializer_shows_the_parts_fitment(self):
        from apps.purchasing.serializers import GoodsReceivedNoteLineItemSerializer

        org = Organization.objects.create(name="Arya Motor GRN", invoice_code="AMG")
        part = Part.objects.create(organization=org, name="Kanvas")
        fitment.replace_fitments(part, [{"brand": "TOYOTA", "model": "Rush", "year_from": 2018}])
        oli = Part.objects.create(organization=org, name="Oli", item_type=Part.ItemType.FLUID)
        serializer = GoodsReceivedNoteLineItemSerializer()
        self.assertEqual(
            [r["label"] for r in serializer.get_part_fitments(SimpleNamespace(part=part))],
            ["Toyota Rush 2018–"],
        )
        self.assertEqual(serializer.get_part_fitments(SimpleNamespace(part=oli)), [])
        self.assertIn("part_fitments", GoodsReceivedNoteLineItemSerializer.Meta.fields)
        self.assertIn("part_item_type", GoodsReceivedNoteLineItemSerializer.Meta.fields)
