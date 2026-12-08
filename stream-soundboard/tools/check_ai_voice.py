"""Read-only preflight: inspect local paths, do not import models or execute plugins."""
import argparse
import importlib.util
import json
from pathlib import Path
from urllib.parse import urlsplit

MEAN_FILES = (
    "runtime/run_rt.py", "ckpts/vocos/vocos.pt",
    "preprocess/ckpts/wavlm_large_finetune.pth",
    "preprocess/ckpts/wavlm_large_cfg.pt", "preprocess/ckpts/fastu2pp_80ms.pt",
    "ckpts/pretrained_models/meanvc2_40ms_40ms.safetensors",
    "src/config/config_40ms_40ms.json",
)


def preflight(config):
    report = {}
    for name in ("beatrice","llvc","meanvc2","rvc"):
        cfg = config.get(name,{})
        if not cfg.get("enabled"):
            report[name] = {"status":"not_configured","missing":[]}
            continue
        missing = []
        def file(path):
            if not path or not Path(path).expanduser().is_file():
                missing.append(str(path or "path not configured"))
        if name in ("beatrice","rvc") and cfg.get("transport")=="rest":
            try:
                p=urlsplit(cfg.get("url",""))
                if (p.scheme!="http" or p.hostname not in ("127.0.0.1","::1")
                    or p.username or p.password or p.port is None or p.path!="/test"
                    or p.query or p.fragment):
                    missing.append("valid literal loopback /test URL")
                rate, frames=int(cfg["rate"]),int(cfg["block_frames"])
                if not 8000<=rate<=48000 or not 128<=frames<=rate:
                    missing.append("valid rate/block")
            except (KeyError,ValueError,TypeError):
                missing.append("valid rate/block/URL")
        elif name=="beatrice" and cfg.get("transport")=="vst3":
            plugin=cfg.get("plugin")
            if not plugin or not Path(plugin).expanduser().exists():
                missing.append(str(plugin or "VST3 path"))
            if importlib.util.find_spec("pedalboard") is None:
                missing.append("pedalboard in lab environment")
        elif name in ("meanvc2","llvc"):
            file(cfg.get("python"))
            root=Path(cfg.get("repo") or ".").expanduser()
            for rel in (MEAN_FILES if name=="meanvc2" else ("infer.py",)):
                file(root/rel)
            for key in (("target_wav",) if name=="meanvc2" else ("checkpoint","config")):
                file(cfg.get(key))
        else:
            missing.append("supported transport")
        report[name]={"status":"missing_requirements" if missing else "paths_ready_unverified",
                      "missing":missing}
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",type=Path,required=True)
    args=parser.parse_args()
    report=preflight(json.loads(args.config.read_text(encoding="utf-8-sig")))
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(int(any(x["status"]!="paths_ready_unverified" for x in report.values())))
