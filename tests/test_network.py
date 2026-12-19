from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from quant.common.network import MAX_BODY, create_app
from quant.data import repository as repo
from quant.master import research


class NetworkTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict("os.environ", QUANT_TOKEN="test-secret"):
            app = create_app(lease=17)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test", headers={"Authorization": "Bearer test-secret"})
        self.addAsyncCleanup(self.client.aclose)

    async def test_workspace_and_api_authentication(self):
        self.client.headers.clear()
        for path in ("/", "/research.js", "/cytoscape.js", "/docs", "/openapi.json"):
            response = await self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers["cache-control"], "no-store")
        spec = response.json()
        self.assertEqual(sum(len(route) for route in spec["paths"].values()), 12)
        for path in ("/runs", "/datasets", "/stock-examples", "/runs/abc"):
            response = await self.client.get(path)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json(), {"error": "令牌无效"})
        with patch.object(research, "submit") as submit:
            response = await self.client.post("/runs", json={"dataset":"sample","strategies":[{"source":"x"}]},
                                              headers={"Authorization":"Bearer wrong"})
            self.assertEqual(response.status_code, 401)
            submit.assert_not_called()

    async def test_preview_submit_resume_and_detail(self):
        data = {"dataset":"sample","strategies":[{"source":"my code","params":{"top":30}}]}
        snapshot = dict(strategies=["a"], tasks=[], edges=[])
        with patch.object(research, "preview", return_value=snapshot) as preview:
            self.assertEqual((await self.client.post("/research/preview", json=data)).json(),snapshot)
            preview.assert_called_once_with("sample", data["strategies"])
        with patch.object(research, "submit", return_value="abc") as submit:
            response = await self.client.post("/runs", json=data)
            submit.assert_called_once_with("sample", data["strategies"])
            self.assertEqual((response.status_code, response.json()), (201, {"run":"abc"}))
        with patch.object(research, "resume", return_value={"run":"xyz"}) as resume:
            response = await self.client.post("/research/resume", json={"run":"abc"})
            self.assertEqual(response.status_code, 201)
            resume.assert_called_once_with("abc", {})
        with patch.object(research, "detail", return_value=None):
            response = await self.client.get("/runs/missing")
            self.assertEqual((response.status_code,response.json()), (404, {"error":"未知批次"}))

    async def test_bad_requests_keep_error_envelope(self):
        with patch.object(research, "submit") as submit:
            response = await self.client.post("/runs", json={"strategies":[]})
            self.assertEqual(response.status_code, 400)
            self.assertIn("error", response.json())
            response = await self.client.post("/runs", json={}, headers={"Content-Length":str(MAX_BODY+1)})
            self.assertEqual(response.status_code, 413)
            submit.assert_not_called()
            submit.side_effect = ValueError("private/path")
            response = await self.client.post("/runs", json={"dataset":"d","strategies":[{"source":"x"}]})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("private", response.text)

    async def test_host_and_claim(self):
        with patch.object(research,"register") as register, patch.object(research,"demand",return_value={"ready":2}):
            response = await self.client.post("/research/hosts",json={"host":"a","slots":3,"memory":500})
            register.assert_called_once_with("a",3,500)
            self.assertEqual(response.json(),{"ready":2})
        with patch.object(research,"claim",return_value={"status":"wait"}) as claim:
            response = await self.client.post("/research/claim",json={"host":"a","worker":"w","slot":0,"memory":50})
            claim.assert_called_once_with("a","w",0,50,17)
            self.assertEqual(response.json(),{"status":"wait"})

    async def test_lease_conflicts_and_error_categories(self):
        key = {"run":"r","name":"task","token":"lease"}
        with patch.object(repo,"update",return_value=False) as update:
            response = await self.client.post("/beat",json=key)
            self.assertEqual((response.status_code,response.json()), (409, {"ok":False}))
            update.assert_called_once_with("r","task","lease","beat",17)
            for category,action in [("database","database_error"), ("","error")]:
                update.return_value = True
                with self.assertLogs(level="WARNING"):
                    response = await self.client.post("/error",json=dict(key,category=category,error="failure"))
                self.assertEqual(response.json(), {"ok":True})
                update.assert_called_with("r","task","lease",action,17,"failure")
