import json
import unittest
from unittest.mock import patch
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory

from werkzeug.security import generate_password_hash

from accounts import database
from app import create_app
from recommend import ROOT, eligible_items, recommend

PASSWORD = "testing-password-27"


class FypTests(unittest.TestCase):
    def setUp(self):
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.db = Path(self.work.name) / "fyp.sqlite3"
        self.app = create_app({"TESTING": True, "DATABASE": self.db})
        self.guest = self.app.test_client()

    def account(self, username, role="child", age=9):
        with database(self.db) as db:
            return db.execute("""
                INSERT INTO account(username,password,role,age)
                VALUES (?,?,?,?) RETURNING id
            """, (username, generate_password_hash(PASSWORD), role, age)).fetchone()["id"]

    def login(self, username, password=PASSWORD):
        client = self.app.test_client()
        self.assertEqual(client.post("/api/login", json={"username": username, "password": password}).status_code, 200)
        return client

    def test_browser_entry_and_assets(self):
        with self.guest.get("/") as page:
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'id="chat-form"', page.data)
        for name in ("app.js", "style.css"):
            with self.guest.get("/static/" + name) as asset:
                self.assertEqual(asset.status_code, 200)

    def test_separate_auth_pages_and_parent_attestation(self):
        sign_in = self.guest.get("/sign-in").get_data(as_text=True)
        register = self.guest.get("/register").get_data(as_text=True)
        self.assertIn('data-mode="login"', sign_in)
        self.assertNotIn('name="parent_for_child"', sign_in)
        self.assertIn('data-mode="register"', register)
        self.assertIn('name="parent_adult"', register)
        self.assertIn('chatterbox.png', sign_in)
        data = {"username": "newreader", "password": PASSWORD, "parent_for_child": True}
        self.assertEqual(self.guest.post("/api/register", json=data | {"age": 8}).status_code, 400)
        self.assertEqual(self.guest.post("/api/register", json=data | {"parent_adult": True}).status_code, 400)
        created = self.guest.post("/api/register", json=data | {"parent_adult": True, "age": 8})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["user"]["role"], "child")
        self.assertEqual(created.json["user"]["age"], 8)
        child = self.login("newreader")
        self.assertEqual(child.get("/sign-in").headers["Location"], "/#account")

    def test_ineligible_items_never_reach_model(self):
        class RecordingModel:
            def score(self, prefs, items):
                self.ids = [item["id"] for item in items]
                return [0.5] * len(items)

        model = RecordingModel()
        recommend(self.db, model, {"age": 9, "kind": "video", "topics": ["space"]})
        self.assertTrue({"v01", "v02"}.issubset(model.ids))
        self.assertTrue(all(not item_id.startswith("x") for item_id in model.ids))
        for age in range(6, 13):
            self.assertFalse(any(item["id"].startswith("x") for item in eligible_items(self.db, age)))
        self.assertEqual(self.guest.get("/api/catalogue/x01?age=9").status_code, 404)
        self.assertEqual(self.guest.get("/api/catalogue?age=13").status_code, 400)

    def test_browse_without_age_lists_only_reviewed_catalogue_items(self):
        all_items = self.guest.get("/api/catalogue").json["items"]
        at_six = self.guest.get("/api/catalogue?age=6").json["items"]
        ids = {item["id"] for item in all_items}
        self.assertTrue({"b01", "b02", "real-nasa-water"}.issubset(ids))
        self.assertFalse(any(item_id.startswith("x") for item_id in ids))
        self.assertNotIn("b02", {item["id"] for item in at_six})
        self.assertEqual(self.guest.get("/api/catalogue/x04").status_code, 404)
        videos = self.guest.get("/api/catalogue?kind=video").json["items"]
        self.assertTrue(videos)
        self.assertTrue(all(item["kind"] == "video" for item in videos))

    def test_multi_turn_and_corrected_preference(self):
        def send(message):
            response = self.guest.post("/api/chat", json={"message": message})
            self.assertEqual(response.status_code, 200)
            return response.json

        self.assertEqual(send("Show me space videos")["status"], "clarify")
        self.assertEqual(send("13")["status"], "clarify")
        result = send("9")
        self.assertEqual(result["status"], "results")
        self.assertTrue(result["items"])
        self.assertTrue(all(item["kind"] == "video" for item in result["items"]))
        self.assertEqual(send("engineering books instead")["items"][0]["kind"], "book")
        self.assertEqual(send("I am 6 and want engineering videos")["status"], "no_match")
        self.guest.post("/api/chat/reset", json={})
        self.assertEqual(send("Show me ocean videos")["status"], "clarify")

    def test_child_activity_and_profile(self):
        response = self.guest.post("/api/register", json={
            "username": "reader", "password": PASSWORD, "age": 9, "role": "admin",
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["user"]["role"], "child")
        child = self.login("reader")
        self.assertEqual(child.get("/api/admin/accounts").status_code, 403)
        self.assertEqual(child.post("/api/chat", json={"message": "space videos"}).json["status"], "results")
        self.assertEqual(len(child.get("/api/history").json["history"]), 1)
        self.assertEqual(child.put("/api/favourites/v01", json={}).status_code, 200)
        self.assertEqual(child.put("/api/favourites/x02", json={}).status_code, 404)
        self.assertEqual(child.put("/api/feedback/v01", json={"rating": 4}).status_code, 200)
        self.assertEqual(len(child.get("/api/favourites").json["favourites"]), 1)
        child.delete("/api/favourites/v01", json={})
        self.assertFalse(child.get("/api/favourites").json["favourites"])
        self.assertEqual(child.patch("/api/profile", json={"name": "Scout", "age": 10}).json["user"]["age"], 10)
        self.assertEqual(child.delete("/api/profile", json={}).status_code, 200)
        self.assertEqual(child.get("/api/history").status_code, 401)

    def test_follow_up_and_history_only_link_eligible_titles(self):
        self.account("reader")
        child = self.login("reader")
        send = lambda message: child.post("/api/chat", json={"message": message}).json
        original = send("space videos")["items"]
        self.assertGreater(len(original), 1)
        self.assertEqual(send("What is that one about?")["status"], "clarify")
        details = send("Tell me about the second one")
        self.assertEqual(details["items"][0]["id"], original[1]["id"])
        self.assertIn(original[1]["description"], details["reply"])
        self.assertEqual(send("How long is it?")["items"][0]["id"], original[1]["id"])
        entry = child.get("/api/history").json["history"][0]
        self.assertEqual(entry["items"][0]["title"], original[1]["title"])
        self.assertEqual(child.get(f"/details/{entry['items'][0]['id']}?age={entry['age']}").status_code, 200)
        with database(self.db) as db:
            db.execute("UPDATE catalogue SET reviewed=0 WHERE id=?", (original[1]["id"],))
        self.assertEqual(send("How long is it?")["status"], "clarify")
        self.assertFalse(child.get("/api/history").json["history"][1]["items"])

    def test_parent_chat_uses_linked_child_age_and_isolated_context(self):
        parent_id = self.account("guardian", "parent", None)
        first = self.account("young_reader", age=6)
        second = self.account("older_reader", age=10)
        unlinked = self.account("unlinked_reader")
        with database(self.db) as db:
            db.executemany("INSERT INTO parent_link VALUES (?,?)", [(parent_id, first), (parent_id, second)])
        parent = self.login("guardian")
        base = lambda child: f"/api/parent/children/{child}"
        chat = lambda child, message: parent.post(base(child) + "/chat", json={"message": message})
        self.assertEqual(chat(first, "space videos").status_code, 403)
        self.assertEqual(parent.post("/api/parent/pin", json={"pin": "247683", "password": PASSWORD}).status_code, 200)
        self.assertEqual(chat(unlinked, "space videos").status_code, 404)
        self.assertEqual(chat(first, "I am 12 and want engineering videos").json["status"], "no_match")
        self.assertEqual(chat(second, "space videos").json["age"], 10)
        self.assertEqual(chat(first, "What about the first one?").json["status"], "clarify")
        self.assertEqual(chat(second, "What about the first one?").json["status"], "details")
        self.assertEqual(parent.post(base(first) + "/chat/reset", json={}).status_code, 200)
        self.assertEqual(chat(second, "What about the first one?").json["status"], "details")
        history = parent.get(base(second) + "/history").json["history"]
        self.assertTrue(all(row["age"] == 10 and row["items"] for row in history))

    def test_metadata_edit_requires_new_review_and_preserves_provider(self):
        self.account("staff", "moderator")
        staff = self.login("staff")
        item_id = "real-wild-robot"
        url = f"/api/moderator/catalogue/{item_id}"
        self.assertEqual(self.guest.patch(url, json={"title": "New title"}).status_code, 401)
        self.assertEqual(staff.patch(url, json={"metadata": {"pages": "bad"}}).status_code, 400)
        self.assertEqual(staff.patch(url, json={"metadata": {"pages": "321"}, "topics": ["robots", "animals"]}).status_code, 200)
        self.assertEqual(self.guest.get(f"/api/catalogue/{item_id}").status_code, 404)
        self.assertEqual(staff.patch(url, json={"reviewed": True}).status_code, 200)
        item = self.guest.get(f"/api/catalogue/{item_id}").json["item"]
        self.assertEqual(item["metadata"]["pages"], 321)
        self.assertEqual(item["metadata"]["author"], "Peter Brown")
        self.assertEqual(staff.patch(url, json={"url": "https://example.org/book", "reviewed": True}).status_code, 200)
        self.assertEqual(self.guest.get(f"/api/catalogue/{item_id}").status_code, 404)

    def test_parent_pin_and_child_permissions(self):
        self.account("administrator", "admin")
        parent_id = self.account("guardian", "parent")
        child_id = self.account("myreader")
        other = self.account("otherreader")
        admin = self.login("administrator")
        parent = self.login("guardian")
        self.assertEqual(admin.put(f"/api/admin/links/{parent_id}/{child_id}", json={}).status_code, 200)
        self.assertEqual(parent.get("/api/parent/children").status_code, 403)
        self.assertEqual(parent.post("/api/parent/pin", json={"pin": "247683", "password": "wrong"}).status_code, 401)
        self.assertEqual(parent.post("/api/parent/pin", json={"pin": "247683", "password": PASSWORD}).status_code, 200)
        self.assertEqual(parent.get(f"/api/parent/children/{other}/history").status_code, 404)
        self.assertEqual(parent.patch(f"/api/parent/children/{child_id}", json={"name": "Reader", "age": 10}).status_code, 200)
        self.assertEqual(parent.put(f"/api/parent/children/{child_id}/favourites/v01", json={}).status_code, 200)
        self.assertEqual(parent.post("/api/parent/children", json={
            "username": "newreader", "password": PASSWORD, "name": "New Reader", "age": 8,
        }).status_code, 201)
        self.assertEqual(len(parent.get("/api/parent/children").json["children"]), 2)
        parent.post("/api/parent/lock", json={})
        self.assertEqual(parent.get(f"/api/parent/children/{child_id}/history").status_code, 403)
        for _ in range(5):
            self.assertEqual(parent.post("/api/parent/pin", json={"pin": "111111"}).status_code, 403)
        self.assertEqual(parent.post("/api/parent/pin", json={"pin": "247683"}).status_code, 429)

    def test_admin_suspension_revokes_login(self):
        self.account("administrator", "admin")
        child_id = self.account("reader")
        admin, child = self.login("administrator"), self.login("reader")
        url = f"/api/admin/accounts/{child_id}"
        self.assertEqual(admin.patch(url, json={"suspended": True}).status_code, 200)
        self.assertEqual(child.get("/api/history").status_code, 401)
        self.assertEqual(admin.patch(url, json={"suspended": False, "password": "new-password-27"}).status_code, 200)
        self.assertEqual(child.post("/api/login", json={"username": "reader", "password": PASSWORD}).status_code, 401)
        self.login("reader", "new-password-27")
        self.assertEqual(admin.delete(url, json={}).status_code, 200)

    def test_moderator_approval_and_deletion(self):
        self.account("staff", "moderator")
        staff = self.login("staff")
        path = "/api/moderator/catalogue"
        self.assertEqual(self.guest.get(path).status_code, 401)
        new_item = {"title": "Test clip", "kind": "video", "description": "Test only",
                    "topics": ["space"], "url": "https://example.com/video"}
        self.assertEqual(staff.post(path, json=new_item | {"url": "javascript:alert(1)"}).status_code, 400)
        created = staff.post(path, json=new_item)
        item = created.json["id"]
        self.assertNotIn(item, {row["id"] for row in eligible_items(self.db, 9)})
        self.assertEqual(staff.patch(path + "/" + item, json={"reviewed": True, "min_age": 9, "max_age": 8}).status_code, 400)
        self.assertEqual(staff.patch(path + "/" + item, json={"reviewed": True, "min_age": 8, "max_age": 10}).status_code, 200)
        self.assertIn(item, {row["id"] for row in eligible_items(self.db, 9)})
        self.assertNotIn(item, {row["id"] for row in eligible_items(self.db, 7)})
        self.assertEqual(staff.delete(path + "/v01", json={}).status_code, 200)
        create_app({"TESTING": True, "DATABASE": self.db})
        self.assertNotIn("v01", {row["id"] for row in eligible_items(self.db, 9)})

    def test_detail_pages_show_the_selected_record(self):
        book = self.guest.get("/api/catalogue?age=9&kind=book").json["items"][0]
        video = self.guest.get("/api/catalogue/v01?age=9").json["item"]
        for item in (book, video):
            response = self.guest.get(f'/details/{item["id"]}?age=9')
            self.assertEqual(response.status_code, 200)
            self.assertIn(item["title"], unescape(response.get_data(as_text=True)))
            self.assertIn(item["description"], unescape(response.get_data(as_text=True)))
        self.assertEqual(self.guest.get("/details/v01?age=12").status_code, 404)
        self.assertEqual(self.guest.get("/details/v01").status_code, 200)
        self.assertEqual(self.guest.get("/details/x01").status_code, 404)

    def test_existing_catalogue_import_and_moderation(self):
        from recommend import initialise_catalogue

        with database(self.db) as db:
            db.execute("DELETE FROM catalogue WHERE id LIKE 'combined-%'")
            db.execute("DROP TABLE catalogue_import")
            db.execute("ALTER TABLE catalogue DROP COLUMN metadata")
        initialise_catalogue(self.db)
        with database(self.db) as db:
            pending = db.execute("SELECT * FROM catalogue WHERE id LIKE 'combined-%'").fetchall()
        self.assertEqual(len(pending), 11)
        self.assertEqual(
            {item["id"] for item in pending if item["reviewed"]},
            {"combined-ec8e47d9de246878", "combined-f1bc6526f6696075"}
        )
        self.assertIn("v01", {item["id"] for item in eligible_items(self.db, 9)})
        self.account("staff", "moderator")
        staff = self.login("staff")
        book = next(item for item in pending if "Fables" in item["title"])
        link = f"/details/{book['id']}?age=9"
        self.assertEqual(self.guest.get(link).status_code, 404)
        moderation = f"/api/moderator/catalogue/{book['id']}"
        self.assertEqual(staff.patch(moderation, json={
            "reviewed": True, "min_age": 6, "max_age": 10,
        }).status_code, 200)
        self.assertIn(b"Aesop", self.guest.get(link).data)
        initialise_catalogue(self.db)
        self.assertEqual(self.guest.get(link).status_code, 200)
        self.assertEqual(staff.delete(moderation, json={}).status_code, 200)
        initialise_catalogue(self.db)
        self.assertEqual(self.guest.get(link).status_code, 404)

    def test_real_examples_have_details_and_enforce_ages(self):
        for kind in ("book", "video"):
            items = [item for item in eligible_items(self.db, 8, kind) if item["id"].startswith("real-")]
            self.assertEqual(len(items), 5)
            for item in items:
                self.assertTrue(item["url"].startswith("https://"))
                self.assertIn("age_source", item["metadata"])
                self.assertEqual(self.guest.get(f'/details/{item["id"]}?age=8').status_code, 200)
        nasa = self.guest.get("/details/real-nasa-water?age=8")
        self.assertIn(b"https://spaceplace.nasa.gov/review/water/", nasa.data)
        self.assertEqual(self.guest.get("/details/real-nasa-water?age=12").status_code, 404)

    def test_public_videos_upgrade_and_reviewed_team_pick(self):
        from recommend import initialise_catalogue

        with database(self.db) as db:
            db.execute("DELETE FROM catalogue_import WHERE name='real-examples-v2'")
            db.execute("""
                INSERT INTO catalogue(id,title,kind,description,topics,reviewed,min_age,max_age,url)
                VALUES ('real-bad-hair-day','Bad Hair Day','video','','["animals"]',1,6,8,
                        'https://pbskids.org/videos/bad-hair-day')
            """)
        initialise_catalogue(self.db)
        self.assertEqual(self.guest.get("/details/real-bad-hair-day?age=8").status_code, 404)
        alice = "/details/combined-ec8e47d9de246878"
        self.assertEqual(self.guest.get(alice + "?age=8").status_code, 404)
        self.assertIn(b"https://www.gutenberg.org/ebooks/11", self.guest.get(alice + "?age=9").data)
        worms = "/details/combined-f1bc6526f6696075"
        self.assertIn(b"https://www.youtube.com/watch?v=l-zc_1vjLnI", self.guest.get(worms + "?age=9").data)
        self.assertEqual(self.guest.get(worms + "?age=11").status_code, 404)

    def test_worms_review_migration_preserves_later_moderation(self):
        from recommend import initialise_catalogue

        with database(self.db) as db:
            db.execute("UPDATE catalogue SET reviewed=0 WHERE id='combined-f1bc6526f6696075'")
        initialise_catalogue(self.db)
        self.assertEqual(self.guest.get("/details/combined-f1bc6526f6696075?age=9").status_code, 404)

    def test_live_lookup_requires_staff_and_import_stays_pending(self):
        self.account("staff", "moderator")
        staff = self.login("staff")
        endpoint = "/api/moderator/catalogue"
        lookup = endpoint + "/lookup?kind=book&q=space"
        self.assertEqual(self.guest.get(lookup).status_code, 401)
        with patch("providers.provider_json", return_value={"docs": [{
            "key": "/works/OL123W", "title": "Space Stories", "author_name": ["Test Author"],
            "cover_i": 123, "first_sentence": ["A test book about space."],
        }]}):
            item = staff.get(lookup).json["items"][0]
        draft = item | {"topics": ["space"], "min_age": 8, "max_age": 9}
        bad = staff.post(endpoint, json=draft | {"reviewed": True})
        self.assertEqual(bad.status_code, 400)
        added = staff.post(endpoint, json=draft)
        self.assertEqual(added.status_code, 201)
        item_id = added.json["id"]
        detail = "/api/catalogue/" + item_id + "?age=8"
        self.assertEqual(self.guest.get(detail).status_code, 404)
        self.assertEqual(staff.post(endpoint, json=draft).status_code, 409)
        self.assertEqual(staff.patch(endpoint + "/" + item_id, json={"reviewed": True}).status_code, 200)
        record = self.guest.get(detail).json["item"]
        self.assertEqual(record["metadata"]["author"], "Test Author")
        self.assertEqual(record["display"]["provider"], "Open Library")

    def test_youtube_api_modes_only_use_provider_endpoints(self):
        from providers import videos
        url = "https://youtu.be/l-zc_1vjLnI"
        with patch("providers.provider_json", return_value={"title": "Worms", "author_name": "Kids"}) as fetch:
            video = videos(url)[0]
            self.assertTrue(fetch.call_args.args[0].endswith("/oembed"))
            self.assertEqual(video["metadata"]["channel"], "Kids")
            self.assertEqual(video["url"], "https://www.youtube.com/watch?v=l-zc_1vjLnI")
        with patch("providers.provider_json", return_value={"items": [{
            "snippet": {"title": "Worms", "publishedAt": "2015-08-31T00:00:00Z"},
            "contentDetails": {"duration": "PT4M34S"},
        }]}):
            self.assertEqual(videos(url, "test-key")[0]["metadata"]["duration_label"], "4 min 34 sec")
        with self.assertRaises(ValueError):
            videos("https://example.com/watch?v=l-zc_1vjLnI")

    def test_evaluation_artifact(self):
        result = json.loads((ROOT / "evaluation.json").read_text(encoding="utf-8"))
        self.assertEqual(result["held_out_queries"], 6)
        for key in ("ann", "topic_overlap_baseline"):
            self.assertTrue(all(0 <= value <= 1 for value in result[key].values()))


if __name__ == "__main__":
    unittest.main()
