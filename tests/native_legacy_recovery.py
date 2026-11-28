"""Native end-to-end fixture: raw source update with a legacy persisted sibling job."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

package=Path(sys.argv[1]).resolve()
version=json.loads((package/"package.json").read_text())["version"]
assert version=="0.9.0"
code=Path.cwd()
python=sys.executable
node=shutil.which("node")
assert node
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp)
    source=root/"source"; source.mkdir()
    state=root/"state"; state.mkdir()
    ready=state/"ready"; ready.mkdir()
    live=root/"serving"; live.mkdir()
    for name in ("fake-home","config","cli/node_modules"):(live/name).mkdir(parents=True)
    (live/"cli/node_modules/openwiki").symlink_to(package,target_is_directory=True)
    settings={"source":str(source),"serving":str(live),"state":str(state),"model_dir":str(root),
              "node":node,"ollama":node}
    cfg=root/"settings.json"; cfg.write_text(json.dumps(settings))
    env=dict(os.environ,OPENWIKI_SUMMARY_SETTINGS=str(cfg))
    demo="Synthetic fixture: the apple is blue."
    new="Synthetic fixture: the apple is bright orange."
    f=source/"Example.md"; f.write_text("# Example\n\n"+demo+"\n")
    (source/"Second.md").write_text("# Second\n\nA separate synthetic note.\n")
    slug=sha256(f.name.encode()).hexdigest()[:16]
    mirror=live/"obsidian-mirror-wiki"
    page=mirror/"openwiki"/f"summary-{slug}.md"
    rawfile=mirror/"openwiki"/f"{slug}.md"
    # Recreate the former transport flags in the test fixture, without copying
    # old user paths or any deployed source data.
    for n in ("settings.py","claim_plan.py"):shutil.copy(code/n,root/n)
    legacy=(code/"raw_sync.py").read_text()
    legacy,n=re.subn(r"    # A one-time actual producer policy.*?(?=    meta=\{\})", "", legacy,flags=re.S)
    assert n==1
    old="ok=call('submit_plan',**claim_plan(rid,mode,'raw',plan,deletes))"
    assert legacy.count(old)==1
    legacy=legacy.replace(old,"ok=call('submit_plan',runId=rid,pages=plan,deletePages=deletes)")
    old_code=root/"legacy.py"; old_code.write_text(legacy)
    def run(path,expected=True):
        result=subprocess.run([python,"-I","-B",str(path)],env=env,capture_output=True,text=True,timeout=120)
        if (result.returncode==0)!=expected:
            raise AssertionError(f"{path.name}: expected success={expected}, rc={result.returncode}\n{result.stdout}\n{result.stderr}")
        return result
    def stage(text):
        ready_path=ready/f"{slug}.json"
        ready_path.write_text(json.dumps({"title":"Example","slug":slug,"model":"qwen3:1.7b",
            "source_sha":sha256(f.read_bytes()).hexdigest(),"items":[{"summary":text,"evidence":text}]}))
    assert "OPENWIKI_OBSIDIAN_SYNC_PASS" in run(old_code).stdout
    stage(demo)
    assert json.loads(run(code/"publish.py").stdout)["written"]==1
    before=page.read_bytes()
    f.write_text("# Example\n\n"+new+"\n")
    raw_error=run(old_code,False)
    assert "OPENWIKI_RAW_SCOPE" in raw_error.stderr,raw_error.stderr
    old_lock=mirror/"openwiki/.run.json"
    assert old_lock.is_file()
    assert page.read_bytes()==before
    assert "OPENWIKI_OBSIDIAN_SYNC_PASS" in run(code/"raw_sync.py").stdout
    assert new in rawfile.read_text()
    assert b"apple is blue" in page.read_bytes(), "raw sync must not overwrite a generated summary"
    assert not old_lock.exists()
    assert "OPENWIKI_OBSIDIAN_NO_CHANGE" in run(code/"raw_sync.py").stdout
    stage(new)
    status=json.loads(run(code/"publish.py").stdout)
    assert status["written"]==1 and status["removed"]==0
    assert new in page.read_text() and sha256(f.read_bytes()).hexdigest() in page.read_text()
    assert new in f.read_text() and not old_lock.exists()
    assert json.loads(run(code/"publish.py").stdout)["written"]==0
print("OPENWIKI_NATIVE_LEGACY_RECOVERY_RAW_SUMMARY_IDEMPOTENT_PASS")
