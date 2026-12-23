// Exact Go stdlib template proof only. No native tokenizer, weights, model,
// service, private source, tool calls or history. Ollama v0.40.21's
// template/template.go collates system messages but keeps their message entries;
// server/prompt.go supplies Think and IsThinkSet. For exactly one system and
// one user with no tools/images, that mapping is fully represented below.
package templateproof

import (
    "bytes"
    "crypto/sha256"
    "encoding/hex"
    "encoding/json"
    "os"
    "path/filepath"
    "runtime"
    "strings"
    "testing"
    "text/template"
)

const templateSHA = "ae370d884f108d16e7cc8fd5259ebc5773a0afa6e078b11f4ed7e39a27e0dfc4"
const tokenizerSHA = "5a7303fcb1a27ede63134a2cbd61d5282c247ca6d769ce4746d4ffa124aedd63"

type message struct { Role string; Content string }
type request struct {
    Model string
    Think *bool
    Stream *bool
    Messages []message
}
type testcase struct {
    Mode int
    RequestJSON string `json:"request_json"`
    RequestSHA string `json:"request_sha"`
    ExpectedSHA string `json:"expected_prompt_sha"`
    ExpectedBytes int `json:"expected_prompt_bytes"`
}
type fixture struct {
    Schema int
    TemplateSHA string `json:"template_sha"`
    TokenizerSHA string `json:"tokenizer_config_sha"`
    AddBOS *bool `json:"add_bos"`
    ParseSpecial *bool `json:"parse_special"`
    TokenizerExecuted *bool `json:"tokenizer_executed"`
    Cases []testcase
}

func sha(raw []byte) string { h:=sha256.Sum256(raw); return hex.EncodeToString(h[:]) }

func TestExactPublicOllamaTemplateSynthetic(t *testing.T) {
    if runtime.Version()!="go1.26.11" { t.Fatal("expected exact Ollama compiler Go1.26.11") }
    root:=os.Getenv("OPENWIKI_TEMPLATE_PROOF_DIR")
    if root=="" { t.Fatal("synthetic fixture directory required") }
    raw,err:=os.ReadFile(filepath.Join(root,"template.txt"))
    if err!=nil || len(raw)!=1723 || sha(raw)!=templateSHA { t.Fatal("public template bytes mismatch") }
    body,err:=os.ReadFile(filepath.Join(root,"case.json"))
    if err!=nil || len(body)>32768 { t.Fatal("synthetic fixture unavailable") }
    var f fixture
    if json.Unmarshal(body,&f)!=nil || f.Schema!=1 || f.TemplateSHA!=templateSHA ||
        f.TokenizerSHA!=tokenizerSHA || f.AddBOS==nil || *f.AddBOS ||
        f.ParseSpecial==nil || !*f.ParseSpecial || f.TokenizerExecuted==nil || *f.TokenizerExecuted ||
        len(f.Cases)!=2 { t.Fatal("synthetic fixture identity or public special-mode mismatch") }
    tmpl,err:=template.New("exact-public-template").Parse(string(raw))
    if err!=nil { t.Fatal("version-matched standard Go parse failed") }
    // Independently fixed from the exact protected generator request bytes
    // and separate static whitespace analysis; not self-derived from this
    // Go renderer. Any future prompt/schema change needs reviewed repinning.
    expectedRequests:=[]string{"a7be7b0e69bef02a35bf98412e7945bfdbd654966d6147d2ff41b3a139abfba4","d9ec42298fcd2e69a74c52fb519c71f03bf841a22702a354695ef1f17d976361"}
    expectedPrompts:=[]string{"18d414ada015ff4cd9f678b065edb60b87655d1b96aa63db28f85dc86c923fa4","3759ee565cd72488a4cb67e9df88fb38453e021c4c1a3c417dcd8ed03343896f"}
    expectedSizes:=[]int{592,515}
    for i,c:=range f.Cases {
        if c.Mode!=i || c.RequestSHA!=expectedRequests[i] || sha([]byte(c.RequestJSON))!=c.RequestSHA ||
            c.ExpectedSHA!=expectedPrompts[i] || c.ExpectedBytes!=expectedSizes[i] {
            t.Fatal("exact synthetic request or independent prompt expectation custody")
        }
        var r request
        if json.Unmarshal([]byte(c.RequestJSON),&r)!=nil || r.Model!="qwen3:1.7b" ||
            r.Think==nil || *r.Think || r.Stream==nil || *r.Stream ||
            len(r.Messages)!=2 || r.Messages[0].Role!="system" || r.Messages[1].Role!="user" {
            t.Fatal("exact two-message request think=false required")
        }
        // Ollama's version-pinned template path has no registered renderer
        // for this exact existing GGUF config, no tools/images in request.
        // A single system message is collected into System, and the original
        // two entries are passed to the template.
        mapping:=map[string]any{"System":r.Messages[0].Content,"Messages":r.Messages,
            "Tools":[]any{},"Response":"","Think":false,"ThinkLevel":"","IsThinkSet":true}
        var out bytes.Buffer
        if tmpl.Execute(&out,mapping)!=nil { t.Fatal("exact synthetic template execution failed") }
        p:=out.String()
        if len(p)!=c.ExpectedBytes || sha(out.Bytes())!=c.ExpectedSHA ||
            !strings.Contains(p," /no_think<|im_end|>\n") ||
            !strings.HasSuffix(p,"<|im_start|>assistant\n<think>\n\n</think>\n\n") ||
            strings.Count(p,"<|im_start|>")!=3 || strings.Count(p,"<|im_end|>")!=2 ||
            strings.Contains(p,"<|endoftext|>") {
            t.Fatalf("synthetic mode %d rendered byte/hash/control-token mismatch: expected bytes=%d sha=%s actual bytes=%d sha=%s",
                i,c.ExpectedBytes,c.ExpectedSHA,len(p),sha(out.Bytes()))
        }
        t.Logf("synthetic mode %d exact rendered prompt bytes=%d sha=%s; no tokenizer count",i,len(p),sha(out.Bytes()))
        mapping["Think"]=true
        out.Reset()
        if tmpl.Execute(&out,mapping)!=nil || bytes.Contains(out.Bytes(),[]byte(" /no_think")) ||
            !bytes.Contains(out.Bytes(),[]byte(" /think<|im_end|>")) || sha(out.Bytes())==c.ExpectedSHA {
            t.Fatal("thinking-true negative did not differ")
        }
    }
}
