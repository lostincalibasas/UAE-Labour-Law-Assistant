"""Download pinned reranker weights to the Hugging Face cache. Run once, online."""

import argparse

from retrieve_rerank import MODELS

FILES = ["config.json", "model.safetensors", "tokenizer*.json", "special_tokens_map.json",
         "sentencepiece.bpe.model", "vocab.txt"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", choices=sorted(MODELS))
    from huggingface_hub import snapshot_download
    for name in parser.parse_args().models:
        repository, revision = MODELS[name]
        print(f"{name}: {snapshot_download(repository, revision=revision, allow_patterns=FILES)}")


if __name__ == "__main__":
    main()
