"""DevHub static format: scaffold a compatible project and check one.

Pure functions, no network and no disk access. The caller (an agent) writes the returned files.
Source of truth: https://github.com/autheo-os/devhub-format (tools/check_format.py, template/).
"""
from __future__ import annotations

import json
import re
from typing import Any

_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$")
_FOLDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
FRAMEWORK_FILES = (
    "next.config.js", "next.config.mjs", "next.config.ts", "vite.config.js", "vite.config.ts",
    "vite.config.mjs", "svelte.config.js", "nuxt.config.ts", "nuxt.config.js", "astro.config.mjs",
    "astro.config.ts", "gatsby-config.js",
)
FRAMEWORK_DEPS = ("next", "vite", "@sveltejs/kit", "nuxt", "astro", "gatsby", "@angular/core",
                  "@remix-run/react", "react-scripts")
ROUTE = [{"pattern": "/", "target": "static"}]
_FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><style>.f{fill:none;stroke:#56d364;stroke-width:2}'
            '.c{fill:none;stroke:#e3b341;stroke-width:2.4}.bg{fill:#0d1117}@media (prefers-color-scheme:light)'
            '{.f{stroke:#1a7f37}.c{stroke:#8a5a00}.bg{fill:#f7f5ef}}</style><rect class="bg" width="32" height="32" rx="6"/>'
            '<path class="f" d="M6 9h8l2 3h10v11H6z"/><path class="c" d="M11 18l3 3 7-7"/></svg>\n')


def _vercel(out: str) -> str:
    return json.dumps({"framework": None, "installCommand": "", "buildCommand": "", "outputDirectory": out,
                       "cleanUrls": True, "fluid": True}, indent=2) + "\n"


def scaffold(project: str, site_dir: str = "site") -> dict[str, Any]:
    """Return every file of a DevHub-format-compatible static project."""
    if not _NAME.match(project):
        raise ValueError("project must be lower-case letters, digits and hyphens (a DNS label).")
    if not _FOLDER.match(site_dir) or site_dir.startswith("_"):
        raise ValueError("site_dir must be a plain folder name such as 'site' or 'dist'.")
    s = site_dir
    files = {
        "vercel.json": _vercel(s),
        "fluid.json": json.dumps({"project": project, "static_dir": s, "routes": ROUTE}, indent=2) + "\n",
        "index.html": ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                       '<title>%s</title><link rel="icon" href="%s/favicon.svg" type="image/svg+xml">'
                       '<meta http-equiv="refresh" content="0; url=%s/"></head><body><p>Redirecting to <a href="%s/">%s</a>.</p></body></html>\n'
                       % (project, s, s, s, project)),
        ".vercelignore": "/_src/\n/README.md\n",
        s + "/index.html": ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                            '<title>%s</title><link rel="icon" href="favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="styles.css">'
                            '</head><body><main><h1>%s</h1><p>Replace this page. Commit and push.</p></main></body></html>\n' % (project, project)),
        s + "/styles.css": "body{font:18px/1.6 system-ui,sans-serif;margin:0;padding:2rem;max-width:40rem}\n",
        s + "/favicon.svg": _FAVICON,
    }
    return {
        "project": project,
        "site_dir": s,
        "files": files,
        "next_steps": [
            "Write every file at the path given (create folders as needed).",
            "Replace %s/index.html with the real site. Use relative links only." % s,
            "Run autheo_devhub_format_check on the final file set, then commit and push the repository.",
            "Deploy with deploy_git (opt-in write tool) or from https://dev.autheo.com. The app is served at https://%s.couchflare.app" % project,
        ],
        "reference": "https://github.com/autheo-os/devhub-format",
    }


def check(files: dict[str, str]) -> dict[str, Any]:
    """Check a {path: text} file set against the DevHub static format."""
    norm = {re.sub(r"^(\./)+|^/+", "", k.replace("\\", "/")): v for k, v in files.items()}
    res: list[dict[str, str]] = []

    def ok(n, m): res.append({"status": "ok", "rule": n, "detail": m})
    def bad(n, m): res.append({"status": "fail", "rule": n, "detail": m})
    def warn(n, m): res.append({"status": "warn", "rule": n, "detail": m})

    def load(path):
        if path not in norm:
            return None, "missing"
        try:
            return json.loads(norm[path].lstrip("﻿")), None
        except ValueError as e:
            return None, "not valid JSON: %s" % e

    site = None
    v, err = load("vercel.json")
    if err:
        bad("root vercel.json", err)
    else:
        site = v.get("outputDirectory")
        miss = [k for k, x in {"framework": None, "installCommand": "", "buildCommand": "", "cleanUrls": True, "fluid": True}.items()
                if k not in v or v[k] != x]
        if miss:
            bad("root vercel.json", "needs " + ", ".join(miss))
        elif not site or site in (".", "./"):
            bad("root vercel.json", "outputDirectory must name the site folder, not the root")
        else:
            ok("root vercel.json", 'no framework, no install or build, outputDirectory "%s"' % site)
        for k in ("routes", "builds", "version"):
            if k in v:
                bad("root vercel.json", 'legacy key "%s" present; remove it' % k)
        for r in v.get("rewrites", []) or []:
            if r.get("source") in ("/(.*)", "/:path*", "/(.*)/"):
                bad("root vercel.json", "catch-all rewrite hides real pages")
    if site and site not in (".", "./"):
        if site + "/index.html" not in norm:
            bad("site folder", "%s/index.html missing" % site)
        else:
            ok("site folder", "%s/index.html present" % site)
        iv, e2 = load(site + "/vercel.json")
        if e2 == "missing":
            ok("vercel.json", "one file is enough; a second one inside %s/ is optional" % site)
        elif e2:
            bad("inner vercel.json", "%s/vercel.json %s" % (site, e2))
        elif iv.get("outputDirectory") != ".":
            bad("inner vercel.json", 'if kept, outputDirectory must be "." (or delete the file)')
        else:
            ok("inner vercel.json", "optional file present and correct")
    f, err = load("fluid.json")
    if err:
        bad("fluid.json", err)
    else:
        p = []
        if not isinstance(f.get("project"), str) or not f.get("project"):
            p.append("project must be a non-empty string")
        if site and f.get("static_dir") != site:
            p.append("static_dir must equal outputDirectory")
        if f.get("routes") != ROUTE:
            p.append('routes must be exactly [{"pattern": "/", "target": "static"}]')
        extra = set(f) - {"project", "static_dir", "routes"}
        if extra:
            p.append("unknown fields: " + ", ".join(sorted(extra)))
        (bad if p else ok)("fluid.json", "; ".join(p) if p else "project, static_dir and the one static route")
    if "index.html" not in norm:
        bad("root index.html", "missing (redirect to the site folder)")
    else:
        m = re.search(r'url=([^"\'>]+)', norm["index.html"])
        tgt = m.group(1).strip().split("/index.html")[0].strip("/") if m else ""
        if site and tgt != site:
            bad("root index.html", "redirect should point at %s/" % site)
        else:
            ok("root index.html", "redirects to %s/" % site)
    if ".vercelignore" in norm:
        un = [l.strip() for l in norm[".vercelignore"].splitlines()
              if l.strip() and not l.startswith("#") and not l.strip().startswith(("/", "!", "*"))]
        (bad if un else ok)(".vercelignore", "unanchored entries %s; start each with /" % un if un else "entries anchored")
    else:
        warn(".vercelignore", "absent (optional; anchor entries with a leading /)")
    pj, err = load("package.json")
    if not err:
        deps = {**pj.get("dependencies", {}), **pj.get("devDependencies", {})}
        hit = [d for d in FRAMEWORK_DEPS if d in deps]
        (bad if hit else ok)("root package.json", "framework dependency %s: move the generator into a subfolder" % hit if hit else "no framework dependency")
    hit = [n for n in FRAMEWORK_FILES if n in norm]
    (bad if hit else ok)("framework marker files", "%s at the root would make the host build it" % hit if hit else "none at the root")
    if site:
        pages = [k for k in norm if k.startswith(site + "/") and k.endswith(".html")]
        absl = [k for k in pages if re.search(r'(?:href|src)="/(?!/)', norm[k])]
        (warn if absl else ok)("relative links", "root-absolute links in %s" % ", ".join(absl[:5]) if absl else "no root-absolute links")
        nofav = [k for k in pages if "favicon.svg" not in norm[k]]
        (warn if nofav else ok)("favicon", "pages without favicon.svg: %s" % ", ".join(nofav[:5]) if nofav else "every page links favicon.svg")
    fails = [r for r in res if r["status"] == "fail"]
    return {"compatible": not fails, "failures": len(fails), "results": res,
            "reference": "https://github.com/autheo-os/devhub-format"}
