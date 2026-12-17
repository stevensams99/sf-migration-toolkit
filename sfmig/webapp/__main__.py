import argparse

from .server import main

p = argparse.ArgumentParser(prog="sfmig.webapp")
p.add_argument("--port", type=int, default=None)
p.add_argument("--no-browser", action="store_true")
a = p.parse_args()
main(open_browser=not a.no_browser, port=a.port)
