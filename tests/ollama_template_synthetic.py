"""Hosted read-only public metadata and exact synthetic request capture.

No Ollama/llama.cpp invocation, no model/weights or private source. The Go
fixture independently executes the exact publicly fetched model template.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import urllib.request
from unittest.mock import patch

import test_summary

TEMPLATE_SHA = "ae370d884f108d16e7cc8fd5259ebc5773a0afa6e078b11f4ed7e39a27e0dfc4"
TOKENIZER_SHA = "5a7303fcb1a27ede63134a2cbd61d5282c247ca6d769ce4746d4ffa124aedd63"
TEMPLATE_URL = ("https://registry.ollama.ai/v2/library/qwen3/blobs/sha256:" + TEMPLATE_SHA)
TOKENIZER_URL = ("https://huggingface.co/Qwen/Qwen3-1.7B/resolve/"
                 "d3e258980a49b060055ea9038dad99d75923f7c4/tokenizer_config.json")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, stage):
    if not condition:
        raise ValueError(stage)


def public_metadata(url, expected_size, expected_sha):
    # Exact public URL only; bounded GET, no credential/header, no weights.
    req=urllib.request.Request(url,headers={"User-Agent":"OpenWiki-synthetic-template-proof"})
    with urllib.request.urlopen(req,timeout=20) as response:
        require(response.geturl().startswith("https://"),"public-https")
        data=response.read(expected_size+1)
    require(len(data)==expected_size and digest(data)==expected_sha,"public-metadata-sha")
    return data


def capture_requests():
    fixture=test_summary.TestLocalPipeline()
    fixture.setUp()
    cases=[]
    try:
        sample="合成測試保留逐字來源。\nSynthetic example, no personal notes."
        for mode in (0,1):
            sent=[]
            class Local:
                def open(self,req,timeout):
                    require(req.full_url=="http://127.0.0.1:11439/api/chat","local-route")
                    sent.append(req.data)
                    return io.StringIO(json.dumps({"model":"qwen3:1.7b","done":True,
                                       "message":{"content":json.dumps({"items":[]})}}))
            with patch.dict(fixture.gen["infer"].__globals__,{"LOCAL":Local()}):
                require(fixture.gen["infer"](sample,mode)==[],"synthetic-infer")
            require(len(sent)==1,"one-request")
            raw=sent[0]
            req=json.loads(raw)
            messages=req["messages"]
            require(set(req)=={"model","stream","think","format","options","messages"}
                    and req["model"]=="qwen3:1.7b" and req["think"] is False
                    and req["stream"] is False and len(messages)==2
                    and [m["role"] for m in messages]==["system","user"]
                    and all(set(m)=={"role","content"} and type(m["content"])is str for m in messages),
                    "exact-two-message-think-false")
            require(req["options"]["num_ctx"]==4096 and req["options"]["num_predict"]==430,
                    "existing-context-and-output-reserve")
            require(sample in messages[1]["content"] if mode==0 else "合成測試保留逐字來源。" in messages[1]["content"],
                    "synthetic-source-present")
            # Independent whitespace analysis of pinned Go template:
            # system retained newline before .System; trim after .System;
            # user suffix is explicit /no_think; assistant empty think block.
            expected=("<|im_start|>system\n\n"+messages[0]["content"]+"<|im_end|>\n"
                      "<|im_start|>user\n"+messages[1]["content"]+" /no_think<|im_end|>\n"
                      "<|im_start|>assistant\n<think>\n\n</think>\n\n").encode()
            cases.append(dict(mode=mode,request_json=raw.decode(),request_sha=digest(raw),
                              expected_prompt_sha=digest(expected),expected_prompt_bytes=len(expected)))
    finally:
        fixture.doCleanups()
    return cases


def main(out):
    # Runner-owned fresh directory. Output only known synthetic material and
    # two official small metadata files; never publish as an artifact.
    directory=Path(out)
    directory.mkdir(mode=0o700,parents=False,exist_ok=False)
    template=public_metadata(TEMPLATE_URL,1723,TEMPLATE_SHA)
    tokenizer=public_metadata(TOKENIZER_URL,9675,TOKENIZER_SHA)
    value=json.loads(tokenizer)
    require(value["add_bos_token"] is False and value["split_special_tokens"] is False,
            "public-tokenizer-special-metadata")
    for key,token in (("151643","<|endoftext|>"),("151644","<|im_start|>"),("151645","<|im_end|>")):
        actual=value["added_tokens_decoder"][key]
        require(actual["special"] is True and actual["content"]==token,"public-special-id")
    data=dict(schema=1,template_sha=TEMPLATE_SHA,tokenizer_config_sha=TOKENIZER_SHA,
              add_bos=False,parse_special=True,tokenizer_executed=False,cases=capture_requests())
    (directory/"template.txt").write_bytes(template)
    (directory/"case.json").write_text(json.dumps(data,ensure_ascii=False))
    print("Synthetic request captures=2, public template/tokenizer metadata exact; no tokenizer executed")


if __name__=="__main__":
    try:
        require(len(sys.argv)==2,"usage")
        main(sys.argv[1])
    except Exception:
        print("Synthetic source/template metadata proof failed; no source bytes printed",file=sys.stderr)
        raise SystemExit(1)
