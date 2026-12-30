"""Pack a completed run into a portable offline HTML player (no server required)."""
import argparse
import base64
import json
from pathlib import Path


def shadow_rows(folder, task, steps):
    """Align the last completed observation with advice for the following action."""
    path = folder / f"{task}.checks.jsonl"
    if not path.exists():
        return None
    rows = []
    with path.open(encoding="utf8") as log, (folder / f"{task}.jsonl").open(encoding="utf8") as trace:
        for i, (line, physical) in enumerate(zip(log, trace, strict=True)):
            item, sample = json.loads(line), json.loads(physical)
            check = item.get("retry_source", item["monitor"])
            if not i == item["env_step"] == check["step"] == sample["step"]:
                raise ValueError("Unaligned monitor and physical steps")
            rows.append(dict(step=i, verdict=check["verdict"], reason=check["reason"],
                             attempt=check["attempt_id"], retry="retry_source" in item,
                             drift=check["drift_m"], table=sample["table"],
                             allow=item["gate"]["allow"] if item["gate"] else None,
                             executed=item["executed_step"]))
    if len(rows) != steps + 1:
        raise ValueError("Incomplete shadow log")
    return rows


def export(folder, output):
    movie = json.loads((folder / "video.json").read_text(encoding="utf8"))
    summaries = json.loads((folder / "summary.json").read_text(encoding="utf8"))
    for chapter, result in zip(movie["chapters"], summaries, strict=True):
        chapter["steps"] = result["steps"]
        chapter["dt"] = result["dt"]
        rows = shadow_rows(folder, result["task"], result["steps"])
        if rows:
            chapter["shadow"] = rows
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
            chapter.update(mode=manifest["checks"]["mode"], budget=result["max_steps"],
                           stop=result["end_reason"])
    template = Path(__file__).with_name("player.html.in").read_text(encoding="utf8")
    metadata = json.dumps(movie, ensure_ascii=False).replace("<", r"\u003c")
    video = base64.b64encode((folder / "replay.mp4").read_bytes()).decode("ascii")
    with output.open("x", encoding="utf8") as out:
        out.write(template.replace("@METADATA@", metadata).replace("@VIDEO@", video))
    print(output.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    export(args.folder, args.out or args.folder / "replay.html")
