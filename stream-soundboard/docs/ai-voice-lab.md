# Phase 6: CPU AI voice lab (experimental)

Four candidates, one source recording, separate output WAVs and JSON. This is an offline comparison harness, not a live integration or a claim that models have been installed or validated. Phase 5 is unchanged.

| Engine | Path | Requirements |
|---|---|---|
| Beatrice | User-installed official VST3 via optional pedalboard host, or compatible local /test REST host | License/model permission; model configuration in host/plugin |
| LLVC | Official infer.py streaming simulation | Trusted checkout, CPU torch/torchaudio, checkpoint and config |
| MeanVC2 | Official runtime/run_rt.py CPU 40ms file mode | Trusted checkout, upstream checkpoints, consented target WAV |
| RVC | w-okada compatible loopback /test PCM16 REST | CPU-capable local edition, selected model, correct rate and buffer |

Upstream references: https://prj-beatrice.com/ ; https://github.com/KoeAI/LLVC ; https://github.com/ASLP-lab/MeanVC2 ; https://github.com/w-okada/voice-changer/blob/master/server/restapi/MMVC_Rest_VoiceChanger.py .
Beatrice is not assumed MIT. The VST3 host is optional and its own licensing must be checked before distribution. LLVC code is MIT, MeanVC2 code Apache-2.0; each weight and reference has separate permissions. Do not redistribute engine binaries, model weights, or voices without checking terms. Only use trusted checkpoints and authorized voice models. Some torch checkpoints execute code on load. Keep engine environments separate; no automatic download.

## Windows CPU experiment

Prepare each engine according to its upstream documentation; explicitly configure CPU mode in the external host. Use trusted official distributions. For VST3 trial, optionally install pedalboard in an isolated lab environment; configure plugin parameters/model as supported by the installed version, or use a compatible loopback host. No guarantee of VST3 model loading or automation compatibility until tested. REST protocol is verified from master source, not every w-okada release; set server input/output rates equal to the config and select the engine/model yourself. Use a fresh session per engine. Never expose a server to LAN or internet. No TLS bypass, proxy or redirect; only literal loopback HTTP.
Copy the JSON example outside the repo, edit paths, enable installed engines. Use a 15–30 second consented speech recording with low/high voices, whispers, sibilants and pauses. For LLVC use Python 3.11 per upstream; MeanVC2 uses its own environment and official model setup. CPU environment variables are applied to file runners, MeanVC2 explicitly requests CPU, RVC/Beatrice CPU selection is external. No CUDA requirement is introduced into StreamSoundboard.

```powershell
cd stream-soundboard
py -3 tools/compare_ai_voice.py --source C:/AI/source.wav --config C:/AI/lab.json --output C:/AI/results
```

The script keeps source unchanged, writes distinct WAVs and report.json. Disabled/unconfigured engines are reported not_configured; failed engines are isolated. Exit 1 unless all four yield non-silent finite audio. Even then status is converted_unverified, not proof of correct speaker or conversion quality. REST chunk p95 includes local transport; file wall RTF includes process start/model load and is not live RTF or latency. Compare loudness, articulation, prosody, noise, quality, memory, CPU and true streaming latency separately. The host may generate leading silence or require a specific buffer; validate waveform duration and listening. No engine can be selected in the main mixer yet. Next stage is a persistent worker, bounded buffers, stale-result rejection, mic-only routing, explicit mute-on-failure and a rehearsal-only switch. Do not deploy to live broadcast before real-engine validation.


## Preflight and asynchronous conversion prototype

```powershell
py -3 tools/check_ai_voice.py --config C:/AI/lab.json
```

Checks local paths without loading executable model files or opening an audio device. "paths_ready_unverified" only confirms paths/configuration, not an installed working model. MeanVC2's official initialization.py --task train_40ms downloads VC/ASR/vocoder and WavLM; its instructions require separately obtaining wavlm_large_finetune.pth from the linked Google Drive. Full Windows binaries require roughly 4 GB free disk according to upstream. LLVC's README describes the pretrained checkpoint and streaming simulation -s; the official repository was inaccessible via the authenticated connector during this iteration, so no checkpoint was downloaded. Beatrice's VST3/voice model terms must be checked independently; RVC REST endpoint is version dependent.

A separate VoiceWorker prototype uses bounded input/output queues and a worker thread, exact blocks, fail-closed silence on starvation or fault, explicit counters and a latched backlog fault. It is NOT connected to live mixer or to an actual AI model yet. A localhost HTTP integration test exercises the REST protocol with a deterministic test server, not an AI engine. File-only adapters remain separate. A persistent streaming adapter for variable-length MeanVC2 chunks and LLVC state is still required. No actual AI conversion or live latency is claimed.


## Windows setup helper

Requirements: Git, 64-bit Python 3.11 with the py launcher, internet access, several GB of free disk space. The default root is `%LOCALAPPDATA%\StreamSoundboard\AI`, change with `-Root`. No admin privileges, existing app Python environment, device driver installation, or automatic execution of downloaded plugins/checkpoints. Existing Git checkouts are checked for expected origin and are not updated. Separate CPU torch 2.5.1 environments are prepared for LLVC and MeanVC2. MeanVC2 installs a minimal runtime dependency set (not upstream training/evaluation stack); imports and inference still need validation. LLVC requirements may require compatibility adjustments on Windows.

From the repository's stream-soundboard folder:

```powershell
# Read-only plan; no directories, downloads or processes.
.\tools\setup_ai_voice.ps1 -PlanOnly
# Prepare code and isolated CPU environments.
.\tools\setup_ai_voice.ps1 -OpenManualPages
# Optional: after checking upstream model terms, also request official model downloads.
.\tools\setup_ai_voice.ps1 -DownloadModels -OpenManualPages
# Select one engine.
.\tools\setup_ai_voice.ps1 -Engine LLVC -DownloadModels
```

LLVC checkpoint is obtained from official Hugging Face LFS, checked against its published SHA256. MeanVC2's own initialization script downloads upstream models; its separate WavLM speaker checkpoint may require manual download into `MeanVC2/preprocess/ckpts/wavlm_large_finetune.pth`. Beatrice and VCClient binaries/models require manual acquisition/configuration. Review each model's terms and only use trusted authorized weights; a checksum verifies bytes, not pickle safety. No automatic license agreement, no automatic plugin or checkpoint load. A model download switch authorizes downloads, not redistribution. The generated `lab.json` starts with all engines disabled; existing `lab.json` is preserved and reruns write `lab.generated.json`. Inspect `setup-report.json`, adjust paths, install optional pedalboard in a separate lab environment if using VST3, and enable only verified configurations. Then run check_ai_voice.py and compare_ai_voice.py as above. Missing files or failed environments are reported independently. The helper has not yet been exercised against live upstream downloads on Windows.
