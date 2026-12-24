"""Release hygiene: no estate-internal names in anything that ships. Run with the engine tests."""
import pathlib, re, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_W = ["ar"+"ca", "town"+"-square", "hyper"+"ion", "sun"+"face", "post"+"office", "hermes[\\\\/]sh"+"ared"]
DENY = re.compile(r"(?i)\b(" + "|".join(_W) + r")\b")
SKIP = {".git", "__pycache__"}

class Hygiene(unittest.TestCase):
    def test_no_internal_terms(self):
        hits = []
        for p in ROOT.rglob("*"):
            if p.is_dir() or SKIP & set(p.parts) or p.name == pathlib.Path(__file__).name: continue
            if p.suffix in (".png", ".gif", ".ico", ".pyc"): continue
            try: t = p.read_text(encoding="utf-8")
            except UnicodeDecodeError: continue
            for i, line in enumerate(t.splitlines(), 1):
                if DENY.search(line): hits.append("%s:%d" % (p.relative_to(ROOT), i))
        self.assertEqual(hits, [], "internal terms in shipped files")

if __name__ == "__main__": unittest.main()
