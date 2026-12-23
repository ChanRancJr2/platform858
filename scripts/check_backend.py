"""Run the backend suite with real disposable PostgreSQL databases and save a portable receipt."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from xml.etree import ElementTree

ROOT=Path(__file__).resolve().parents[1]
LOCAL=ROOT/".local"
PROOF=LOCAL/"resume"/"proof"


def run():
    env={k:v for k,v in os.environ.items() if not k.startswith("ACADEMY_CLOUD")}
    temp=LOCAL/"buildtmp"
    temp.mkdir(parents=True,exist_ok=True)
    PROOF.mkdir(exist_ok=True,parents=True)
    xml=PROOF/"release.xml"
    base=temp/("test-"+uuid4().hex)
    env.update(PYTHONUTF8="1",TMP=str(temp),TEMP=str(temp),ACADEMY_TEST_DB="disposable",APP858_ENV="test")
    exe=LOCAL/"engine"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    subprocess.run([exe,"-X","utf8","-m","pytest","-q","--tb=short","-p","no:cacheprovider",
                    "--basetemp="+str(base),"tests","--junitxml="+str(xml)],env=env,cwd=ROOT/"backend",check=True)
    suite=ElementTree.parse(xml).find("testsuite")
    counts={key:int(suite.attrib[key]) for key in ("tests","errors","failures","skipped")}
    passed=sorted(case.attrib["classname"]+"."+case.attrib["name"] for case in suite.findall("testcase"))
    if counts["tests"]!=len(set(passed)) or not passed or any(counts[k] for k in ("errors","failures","skipped")):
        raise RuntimeError("测试未全部执行或存在重复记录，请检查本机 JUnit 结果")
    record=dict(**counts,seconds=float(suite.attrib["time"]),postgres="disposable",cloud_batch=False,passed=passed)
    target=PROOF/"tests.json"
    target.write_text(json.dumps(record,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print("后端测试通过",counts["tests"],"项，已生成 .local/resume/proof/tests.json")


if __name__=="__main__":run()
