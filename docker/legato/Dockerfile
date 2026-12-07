# LEGATO 2 (guang-yng/legato, MIT code; weights guang-yang/legato-2: Llama 3.2 Community License + AGPL-3.0
# YOLO segmenter, gated on Hugging Face). System image -> ABC (byte-level Mllama decoder, frozen Llama 3.2
# vision encoder, 0.9B). ABC -> MusicXML with the repo's abc2xml.py (no MuseScore 3 rewrite).
# The gated weights need a token at build time: omrbench images build legato passes
# ~/.cache/huggingface/token as the BuildKit secret `hf_token`. Torch CUDA wheels on the CPU base (as smt).
# Build context is the repo root.
ARG BASE_IMAGE=omrbench/base:cpu
FROM ${BASE_IMAGE}

ARG LEGATO_COMMIT=052c3b9701188d7bc1f3f3295294372796b8a418
ENV HF_HOME=/opt/hf PYTHONPATH=/opt/legato/src

RUN apt-get update \
 && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/* \
 && git init -q /opt/legato/src \
 && git -C /opt/legato/src fetch -q --depth 1 https://github.com/guang-yng/legato.git "$LEGATO_COMMIT" \
 && git -C /opt/legato/src checkout -q FETCH_HEAD \
 && rm -rf /opt/legato/src/.git

# versions from the repo's requirements.txt (inference subset)
RUN python3 -m venv /opt/legato/venv \
 && /opt/legato/venv/bin/pip install --no-cache-dir --upgrade pip \
 && /opt/legato/venv/bin/pip install --no-cache-dir torch==2.6.0 torchvision==0.21.0 \
      --index-url https://download.pytorch.org/whl/cu126 \
 && /opt/legato/venv/bin/pip install --no-cache-dir transformers==4.54.0 accelerate==1.8.0 \
      pillow==11.1.0 numpy==1.26.4 pyparsing==3.3.3 ultralytics==8.4.14 tqdm huggingface_hub

ARG LEGATO_REVISION=b45b36b9ed254c62b771da5d0bfd463f8fa87113
RUN --mount=type=secret,id=hf_token \
    HF_TOKEN="$(cat /run/secrets/hf_token)" /opt/legato/venv/bin/python -c "\
from huggingface_hub import snapshot_download; \
print(snapshot_download('guang-yang/legato-2', revision='$LEGATO_REVISION', local_dir='/opt/legato/model'))" \
 && rm -rf /opt/legato/model/.cache && chmod -R a+rX /opt/legato/model
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 YOLO_CONFIG_DIR=/tmp/yolo LEGATO_MODEL=/opt/legato/model
COPY docker/legato/adapter.py /opt/legato/adapter.py
RUN printf '#!/bin/sh\nexec /opt/legato/venv/bin/python /opt/legato/adapter.py "$@"\n' > /usr/local/bin/legato \
 && chmod +x /usr/local/bin/legato
ENTRYPOINT []
