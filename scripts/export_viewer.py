"""Export a ledger's runs as a static copy of the log viewer that opens without a database or server.

Usage: RECORDS_AGENT_DB=var/<name>.db uv run python scripts/export_viewer.py results_viewer/<name> ["Title"]

Writes <out>/index.html (the viewer's own index.html, unchanged apart from two script tags) and
<out>/data.js with everything the viewer's API would return: the overview, every thread and the
firm memory. A small shim answers the viewer's /api/... fetches from data.js, so the page works
from file:// or any static host.

The viewer reads case data (tasks, projects) from the records_agent package on the path, so export
with the same code and data the runs used (PYTHONPATH=<checkout>/src for an older checkout).
"""
import json
import sys
from pathlib import Path

from records_agent.viewer.server import INDEX, memory_view, overview, thread_detail

SHIM = """<script src="data.js"></script>
<script>
// Static export: answer the viewer's API calls from data.js instead of a server.
(() => {
  const D = window.VIEWER_DATA;
  const json = (v, status = 200) => Promise.resolve(new Response(JSON.stringify(v), {status}));
  window.fetch = async (url) => {
    const u = new URL(url, "http://export");
    if (u.pathname === "/api/overview") return json(D.overview);
    if (u.pathname === "/api/memory") return json(D.memory);
    if (u.pathname === "/api/thread") {
      const t = D.threads[u.searchParams.get("id")];
      return t ? json(t) : json({error: "Unknown thread"}, 404);
    }
    return json({error: "Not in this export"}, 404);
  };
})();
</script>
"""


def export(out: Path, title: str | None = None) -> None:
    ov = overview()
    data = {
        "overview": ov,
        "memory": memory_view(),
        "threads": {t["thread_id"]: thread_detail(t["thread_id"]) for t in ov["threads"]},
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "data.js").write_text("window.VIEWER_DATA = " + json.dumps(data, default=str) + ";\n")
    html = INDEX.read_text()
    if title:
        html = html.replace("<title>Casebot Logs</title>", f"<title>{title}</title>", 1)
    (out / "index.html").write_text(html.replace("<script>", SHIM + "<script>", 1))
    print(f"{out}: {len(data['threads'])} threads, data.js {(out / 'data.js').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    export(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else None)
