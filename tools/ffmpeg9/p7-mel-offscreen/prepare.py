"""Exact read-only source lock replay; local CI scratch directories only."""
import json
from pathlib import Path
import subprocess
import sys

def git(*args):
    return subprocess.check_output(["git", *map(str,args)])
def checkout(target, url, commit):
    target.mkdir(parents=True,exist_ok=True)
    git("-C",target,"init","--quiet")
    git("-C",target,"fetch","--depth=1","--no-tags",url,commit)
    git("-C",target,"checkout","--quiet","--detach","FETCH_HEAD")
    assert git("-C",target,"rev-parse","HEAD").decode().strip()==commit

plan=json.loads(Path("tools/ffmpeg9/combined-sources.lock.json").read_text())["source"]
assert plan["libplacebo"]["commit"]=="275f7dea27924cdd34ab2e6c20e448b6bc4fab65"
assert plan["patchRepo"]["commit"]=="3a35b70d10a16c81ab0f1b19146d0200e2d3f4b5"
target=Path(sys.argv[1])
checkout(target,plan["libplacebo"]["url"],plan["libplacebo"]["commit"])
for item in plan["submodules"]:
    if item["path"].startswith("3rdparty/"):
        checkout(target/item["path"],item["url"],item["commit"])
patchrepo=target.parent/"vidall-player-patches"
checkout(patchrepo,plan["patchRepo"]["url"],plan["patchRepo"]["commit"])
n=0
for item in plan["patchRepo"]["patches"]:
    if item["target"]!="libplacebo":
        continue
    patch=patchrepo/item["path"]
    assert patch.stat().st_size==item["size"]
    assert git("-C",patchrepo,"hash-object",patch).decode().strip()==item["gitBlob"]
    git("-C",target,"apply","--check",patch)
    git("-C",target,"apply",patch)
    n+=1
    print("Applied",item["gitBlob"],item["path"],flush=True)
assert n==3
