import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

import httpx


package = ModuleType("_test_publisher_directory")
package.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[package.__name__] = package
directory = importlib.import_module(package.__name__ + ".publisher_directory")


def row(name, site):
    return {"label": {"value": name + " (software)"}, "resource": {"value": "http://dbpedia.org/resource/" + name},
            "site": {"value": site}}


class DirectoryTest(unittest.TestCase):
    def test_directory_candidate_is_not_an_ownership_verdict(self):
        def respond(req):
            self.assertEqual(req.url.host, "dbpedia.org")
            self.assertIn("<http://dbpedia.org/resource/Sample_Studio_(software)>", req.url.params["query"])
            data = {"results": {"bindings": [row("Sample Studio", "https://www.sample.org/%7Csample.org")]}}
            data["results"]["bindings"][0]["resource"]["value"] = "http://dbpedia.org/resource/Sample_Studio"
            return httpx.Response(200, json=data)
        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(directory.httpx, "Client", return_value=client):
            candidate, = directory.lookup("Sample Studio")
        self.assertEqual(candidate["source_type"], "publisher_candidate")
        self.assertEqual(candidate["url"], "https://www.sample.org/")
        self.assertIn("https://dbpedia.org/resource/Sample_Studio", candidate["source_basis"])

    def test_ambiguous_and_private_destinations_are_not_selected(self):
        def lookup(rows):
            return directory._candidates("Project", {"results": {"bindings": rows}})
        self.assertEqual(lookup([row("Project", "https://a.org"), row("Project", "https://b.org")]), ())
        for site in ("file:///tmp/private", "https://127.0.0.1", "https://name:password@valid.org/private",
                     "https://internal.corp.local", "https://redirect.org:8299"):
            self.assertEqual(lookup([row("Project", site)]), ())
        self.assertEqual(lookup([row("unrelated", "https://another.org")]), ())

    def test_private_input_and_query_fragments_never_leave_the_process(self):
        with patch.object(directory.httpx, "Client", side_effect=AssertionError("unexpected request")):
            for name in ('A" } UNION {', "sk-superSecretToken", "我的邮箱", "G:\\notes", "user@example.org",
                         "Bearer abc12345678", "我的联系人", "S" * 100):
                self.assertEqual(directory.lookup(name), ())

    def test_timeout_or_oversized_response_returns_empty(self):
        def timeout(req):
            raise httpx.ReadTimeout("test", request=req)
        for response in (timeout, lambda req: httpx.Response(200, content=b" " * 35000),
                         lambda req: httpx.Response(503), lambda req: httpx.Response(200, text="not JSON")):
            client = httpx.Client(transport=httpx.MockTransport(response))
            with patch.object(directory.httpx, "Client", return_value=client):
                self.assertEqual(directory.lookup("Example"), ())
