from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


SCRIPT = Path(__file__).resolve().parents[1] / ".agents/skills/project-map/scripts/project_map.py"


class ProjectMapFind(unittest.TestCase):
    def invoke(self, *words, result, code=0):
        output = io.StringIO()
        with patch.dict("os.environ", MAP_BASE_URL="https://example.invalid/project-map",
                        MAP_AI_TOKEN="test-token"), patch("http.client.HTTPSConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(result).encode()
            with patch.object(sys, "argv", [str(SCRIPT), "find", *words]), \
                    redirect_stdout(output), redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as exit_status:
                runpy.run_path(str(SCRIPT), run_name="__main__")
            self.assertEqual(exit_status.exception.code, code)
            if code:
                connect.assert_not_called()
                return
            self.assertEqual(json.loads(output.getvalue()), result)
            client.request.assert_called_once()
            method, path, body, headers = client.request.call_args.args
            self.assertEqual(method, "GET")
            self.assertIsNone(body)
            self.assertEqual(headers["Authorization"], "Bearer test-token")
            self.assertEqual(urlsplit(path).path, "/project-map/api/nodes/search")
            self.assertEqual(parse_qs(urlsplit(path).query), {"keyword": list(words)})

    def test_keywords_and_ambiguous_matches(self):
        self.invoke("交付", "讨论", "协作", result=[{"id": 1}, {"id": 2}])

    def test_phrase_and_no_matches(self):
        self.invoke("C++ 项目 #1 & 100%_?", result=[])

    def test_keywords_required(self):
        self.invoke(result=[], code=2)
