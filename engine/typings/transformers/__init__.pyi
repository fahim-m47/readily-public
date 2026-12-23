# The part of transformers the Engine calls, for the tokenizer VibeVoice carries.
from pathlib import Path

class PreTrainedTokenizerBase: ...

class AutoTokenizer:
    @classmethod
    def from_pretrained(
        cls, pretrained_model_name_or_path: str | Path
    ) -> PreTrainedTokenizerBase: ...
