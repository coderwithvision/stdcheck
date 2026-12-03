import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["STDCHECK_DATA"] = tempfile.mkdtemp(prefix="stdcheck_test_")
