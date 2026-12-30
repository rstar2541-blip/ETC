"""웹 화면 서버: 올리기 → 계획 → 만들기 → 받기, 다른 파일은 내주지 않기."""

import io
import json
import time
import unittest

from . import material as mt
import app as web


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        web.WORKSPACE = mt.folder() / "web"
        web.WORKSPACE.mkdir(exist_ok=True)
        cls.c = web.app.test_client()

    def wait(self, job: str, *status: str) -> dict:
        for _ in range(600):
            d = self.c.get(f"/api/jobs/{job}").get_json()
            if d["status"] == "error":
                self.fail(d["error"] + "\n" + "\n".join(d["logs"]))
            if d["status"] in status:
                return d
            time.sleep(0.1)
        self.fail("시간이 너무 오래 걸림")

    def upload(self, paths, **form) -> str:
        files = [(io.BytesIO(p.read_bytes()), p.name) for p in paths]
        r = self.c.post("/api/jobs", data={"media": files, **{k: v if isinstance(v, str) else json.dumps(v) for k, v in form.items()}},
                        content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()["id"]

    def test_montage_from_upload_to_download(self):
        job = self.upload([mt.clip("a.mp4", 1), mt.photo("c.jpg", 7)], options={"mode": "montage", "fit_seconds": 5, "title": "봄"}, info={})
        d = self.wait(job, "ready")
        self.assertEqual((d["mode"], len(d["media"]), d["wan"]), ("montage", 2, False))
        clips = {m["file"] for m in d["media"]}
        self.assertTrue(all(s["clip"] in clips for s in d["plan"]["shots"]))
        self.assertEqual(self.c.get(d["media"][0]["thumb"]).status_code, 200)
        self.assertEqual(self.c.get(f"/api/jobs/{job}/frame/0?t=1.5").mimetype, "image/jpeg")
        self.assertEqual(self.c.get(f"/api/jobs/{job}/frame/9?t=1.5").status_code, 404)
        plan = {"mode": "montage", "title": "여름", "shots": d["plan"]["shots"], "post_caption": "글", "hashtags": ["#여름"]}
        r = self.c.post(f"/api/jobs/{job}/render", data={"payload": json.dumps({"plan": plan, "options": {"quality": "draft"}})})
        self.assertEqual(r.status_code, 200)
        o = self.wait(job, "done")["outputs"]
        self.assertEqual(o["clips"][0]["title"], "여름")
        self.assertIn("#여름", o["caption"])
        base = f"/api/jobs/{job}/file/"
        video = self.c.get(base + o["clips"][0]["layouts"]["9:16"]["video"])
        self.assertEqual((video.status_code, video.mimetype), (200, "video/mp4"))
        for name in ("input/01_a.mp4", "../../app.py", "reel_timeline.json", "media/media.json"):
            self.assertEqual(self.c.get(base + name).status_code, 404, name)

    def test_review_waits_for_the_script(self):
        job = self.upload([mt.photo("c.jpg", 7)], options={"mode": "review", "script_mode": "template", "tts": "none", "fit_seconds": 15},
                          info={"name": "버터", "target_seconds": 15}, manual_script="[1] 버터가 부드러워요")
        d = self.wait(job, "ready")
        self.assertEqual((d["mode"], d["script"]["scenes"][0]["narration"]), ("review", "버터가 부드러워요"))
        self.assertEqual(d["options"]["fit_seconds"], 0.0)
        empty = self.c.post(f"/api/jobs/{job}/render", data={"payload": json.dumps({"script": {"title": "", "scenes": []}})})
        self.assertEqual(empty.status_code, 400)

    def test_bad_requests(self):
        self.assertEqual(self.c.post("/api/jobs", data={}).status_code, 400)
        self.assertEqual(self.c.get("/api/jobs/nothing").status_code, 404)
        self.assertEqual(self.c.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
