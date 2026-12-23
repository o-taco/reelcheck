"""Every pretrained model the zero-training pipeline uses, pinned to a revision.

Nothing here is trained. Loaders are cached so each model loads once per process.
Download names change: run `python check_models.py` before relying on any of them.
"""
import functools
import os

import torch

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
THREADS = int(os.getenv("ZS_THREADS") or max(1, (os.cpu_count() or 4) // 2))   # classify.py sets it per worker


def use_threads():
    """Set torch's thread count back to THREADS. silero_vad sets it to 1 on import and funasr
    sets it to its own ncpu, which slowed Demucs and the text models by 2-4x. Call before heavy steps."""
    torch.set_num_threads(THREADS)


use_threads()

# (repo id, revision). Revisions are commit hashes or tags checked on 2026-12-21.
WHISPER = ("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120")
EMOTION = ("emotion2vec/emotion2vec_plus_base", "b318240bfe67db81a8c572ecb37ce9c3759b81c9")  # run by funasr
CLAP = ("laion/clap-htsat-unfused", "8fa0f1c6d0433df6e97c127f64b2a1d6c0dcda8a")
PROPAGANDA = ("QCRI/PropagandaTechniquesAnalysis-en-BERT", "v0.1.0")
PROPAGANDA_TOKENIZER = ("google-bert/bert-base-cased", "cd5ef92a9fb2f889e972770a36d4ed042daf221e")
MEME_PERSUASION = ("nishan-chatterjee/multilingual-persuasion-detection-from-text",
                   "996e640d05d9ae5aa1eca93445f528de584c9313")
NLI = ("MoritzLaurer/deberta-v3-base-zeroshot-v2.0", "8e7e5af5983a0ddb1a5b45a38b129ab69e2258e8")
DEMUCS = "htdemucs"   # torch hub checkpoint from the demucs package (v4.1.0)


# ---------------------------------------------------------------- speech
@functools.cache
def load_whisper():
    from faster_whisper import WhisperModel
    from huggingface_hub import snapshot_download
    path = snapshot_download(WHISPER[0], revision=WHISPER[1])
    return WhisperModel(path, device=DEVICE, compute_type="int8" if DEVICE == "cpu" else "float16", cpu_threads=THREADS)


@functools.cache
def load_vad():
    from silero_vad import load_silero_vad
    model = load_silero_vad()
    use_threads()
    return model


@functools.cache
def load_emotion():
    """emotion2vec+ base (9 emotions). Returns None if funasr can't load it."""
    try:
        from funasr import AutoModel
        from huggingface_hub import snapshot_download
        # only the files funasr reads: on Windows, some repo extras failed to save (symlink error)
        path = snapshot_download(EMOTION[0], revision=EMOTION[1], allow_patterns=["*.pt", "*.json", "*.txt", "*.yaml"])
        return AutoModel(model=path, disable_update=True,
                         disable_pbar=True, log_level="ERROR", ncpu=THREADS)
    except Exception as e:  # noqa: BLE001  (optional feature)
        print("emotion2vec+ unavailable:", repr(e)[:200])
        return None


@functools.cache
def load_demucs():
    from demucs.pretrained import get_model
    model = get_model(DEMUCS)
    return model.to(DEVICE).eval()


# ---------------------------------------------------------------- audio mood
@functools.cache
def load_clap():
    from transformers import ClapModel, ClapProcessor
    model = ClapModel.from_pretrained(CLAP[0], revision=CLAP[1]).to(DEVICE).eval()
    return model, ClapProcessor.from_pretrained(CLAP[0], revision=CLAP[1])


# ---------------------------------------------------------------- on-screen text
@functools.cache
def load_ocr():
    """RapidOCR. On the GPU when onnxruntime-gpu is installed (about 2x faster: OCR is the slowest
    video step), else on the CPU. onnxruntime-gpu must match torch's CUDA: 1.23.x for CUDA 12."""
    import onnxruntime
    from rapidocr_onnxruntime import RapidOCR
    gpu = DEVICE == "cuda" and "CUDAExecutionProvider" in onnxruntime.get_available_providers()
    return RapidOCR(det_use_cuda=gpu, cls_use_cuda=gpu, rec_use_cuda=gpu)


# ---------------------------------------------------------------- text
def text_model_to_device(model):
    """On the GPU the text models are stored at half precision: they only run for about a second per
    reel, and at full size the whole set no longer fits in an 8 GB GPU next to other programs."""
    model = model.to(DEVICE).eval()
    return model.half() if DEVICE == "cuda" else model


PROPAGANDA_TAGS = (
    "<PAD>", "O",
    "Name_Calling,Labeling", "Repetition", "Slogans", "Appeal_to_fear-prejudice", "Doubt",
    "Exaggeration,Minimisation", "Flag-Waving", "Loaded_Language",
    "Reductio_ad_hitlerum", "Bandwagon",
    "Causal_Oversimplification", "Obfuscation,Intentional_Vagueness,Confusion", "Appeal_to_Authority",
    "Black-and-White_Fallacy", "Thought-terminating_Cliches", "Red_Herring", "Straw_Men", "Whataboutism",
)


class _PropagandaBert(torch.nn.Module):
    """Inference-only copy of the QCRI model.py (Da San Martino et al., EMNLP 2019).

    Copied instead of run as remote code. Token head: 20 tags (above); sequence head:
    non-propaganda / propaganda; a gate from the sequence logits scales the token logits.
    """

    def __init__(self, config):
        super().__init__()
        from transformers import BertModel
        self.bert = BertModel(config)
        self.classifier = torch.nn.ModuleList([
            torch.nn.Linear(config.hidden_size, len(PROPAGANDA_TAGS)),
            torch.nn.Linear(config.hidden_size, 2),
        ])
        self.masking_gate = torch.nn.Linear(2, 1)
        self.merge_classifier_1 = torch.nn.Linear(len(PROPAGANDA_TAGS) + 2, len(PROPAGANDA_TAGS))  # unused

    def forward(self, input_ids, attention_mask):
        out = self.bert(input_ids, attention_mask=attention_mask)
        token_logits = self.classifier[0](out[0])
        sequence_logits = self.classifier[1](out[1])
        gate = torch.sigmoid(self.masking_gate(sequence_logits))
        return token_logits * gate[:, None, :], sequence_logits


@functools.cache
def load_propaganda():
    from huggingface_hub import hf_hub_download
    from transformers import BertConfig, BertTokenizerFast
    repo, rev = PROPAGANDA
    config = BertConfig.from_pretrained(repo, revision=rev)
    model = _PropagandaBert(config)
    state = torch.load(hf_hub_download(repo, "pytorch_model.bin", revision=rev),
                       map_location="cpu", weights_only=True)
    state = {k: v for k, v in state.items() if not k.endswith("position_ids")}
    missing, unexpected = model.load_state_dict(state, strict=False)
    if missing or unexpected:
        raise RuntimeError(f"QCRI weights do not match: missing={missing} unexpected={unexpected}")
    tok = BertTokenizerFast.from_pretrained(PROPAGANDA_TOKENIZER[0], revision=PROPAGANDA_TOKENIZER[1])
    return text_model_to_device(model), tok


@functools.cache
def load_meme_persuasion():
    """SemEval 2024 Task 4 meme-text model (mBART-50, GPL-3.0, research use only)."""
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    repo, rev = MEME_PERSUASION
    model = text_model_to_device(AutoModelForSequenceClassification.from_pretrained(repo, revision=rev))
    tok = AutoTokenizer.from_pretrained(repo, revision=rev)
    return model, tok, _meme_hierarchy()


def _meme_hierarchy():
    """Node order and ancestor matrix, copied from the model's inference.py."""
    edges = [
        ("ROOT", "Logos"),
        ("Logos", "Repetition"), ("Logos", "Obfuscation, Intentional vagueness, Confusion"),
        ("Logos", "Reasoning"), ("Logos", "Justification"),
        ("Justification", "Slogans"), ("Justification", "Bandwagon"), ("Justification", "Appeal to authority"),
        ("Justification", "Flag-waving"), ("Justification", "Appeal to fear/prejudice"),
        ("Reasoning", "Simplification"),
        ("Simplification", "Causal Oversimplification"), ("Simplification", "Black-and-white Fallacy/Dictatorship"),
        ("Simplification", "Thought-terminating cliché"),
        ("Reasoning", "Distraction"),
        ("Distraction", "Misrepresentation of Someone's Position (Straw Man)"),
        ("Distraction", "Presenting Irrelevant Data (Red Herring)"), ("Distraction", "Whataboutism"),
        ("ROOT", "Ethos"),
        ("Ethos", "Appeal to authority"), ("Ethos", "Glittering generalities (Virtue)"), ("Ethos", "Bandwagon"),
        ("Ethos", "Ad Hominem"), ("Ethos", "Transfer"),
        ("Ad Hominem", "Doubt"), ("Ad Hominem", "Name calling/Labeling"), ("Ad Hominem", "Smears"),
        ("Ad Hominem", "Reductio ad hitlerum"), ("Ad Hominem", "Whataboutism"),
        ("ROOT", "Pathos"),
        ("Pathos", "Exaggeration/Minimisation"), ("Pathos", "Loaded Language"),
        ("Pathos", "Appeal to (Strong) Emotions"), ("Pathos", "Appeal to fear/prejudice"),
        ("Pathos", "Flag-waving"), ("Pathos", "Transfer"),
    ]
    nodes = []
    for a, b in edges:
        for n in (a, b):
            if n not in nodes:
                nodes.append(n)
    return nodes


@functools.cache
def load_nli():
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    repo, rev = NLI
    model = text_model_to_device(AutoModelForSequenceClassification.from_pretrained(repo, revision=rev))
    tok = AutoTokenizer.from_pretrained(repo, revision=rev)
    entail = [i for i, name in model.config.id2label.items() if name.lower().startswith("entail")]
    if len(entail) != 1:
        raise RuntimeError(f"NLI model has no single entailment label: {model.config.id2label}")
    return model, tok, entail[0]
