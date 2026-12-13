# Third-party notices for the memory_core local installer bundle

The ZIP contains no GGUF model weights. The installer downloads the required LFM2.5 chat and embedding weights from the official repositories listed below. Copies of model and runtime license notices are included.

## Liquid AI models and licenses

| Use | Upstream repository | License copy |
|---|---|---|
| Downloaded by installer: LFM2.5-1.2B-Instruct Q4_K_M | [LiquidAI/LFM2.5-1.2B-Instruct-GGUF](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF) | `models/lfm25/LICENSE` |
| Downloaded by installer: LFM2.5-Embedding-350M Q4_K_M | [LiquidAI/LFM2.5-Embedding-350M-GGUF](https://huggingface.co/LiquidAI/LFM2.5-Embedding-350M-GGUF) | `models/embedding/LICENSE` |
| Benchmark reference only; not downloaded by installer: LFM3-1.7B Q4_K_M | [LiquidAI/LFM3-1.7B-GGUF](https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF) | `models/lfm3/LICENSE` |

The downloaded model files are subject to Liquid AI’s LFM Open License v1.0. The license permits redistribution with its required license and attribution notices. Commercial use by a legal entity with annual revenue of USD 10 million or more requires a separate commercial license. Read the included license text and Liquid AI’s [license guide](https://docs.liquid.ai/lfm/help/model-license) before using or redistributing model weights. The checked upstream model repositories did not provide separate `NOTICE` files.

The included license copies came from the official repository files: [LFM2.5-1.2B-Instruct LICENSE](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF/resolve/main/LICENSE), [LFM2.5-Embedding-350M LICENSE](https://huggingface.co/LiquidAI/LFM2.5-Embedding-350M-GGUF/resolve/main/LICENSE), and [LFM3-1.7B LICENSE](https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF/resolve/main/LICENSE). Liquid AI’s [full LFM Open License v1.0](https://www.liquid.ai/lfm-license) is the controlling text.

## llama.cpp runtimes

The ZIP contains the tested Linux AArch64 build under `vendor/llama.cpp/build/bin/` and the official Windows x64 CPU runtime archive at `vendor/llama.cpp/llama-b12977-bin-win-cpu-x64.zip`. The Windows archive is from llama.cpp release `b12977`: [official release asset](https://github.com/ggml-org/llama.cpp/releases/download/b12977/llama-b12977-bin-win-cpu-x64.zip). GitHub lists SHA-256 `1c61e1b217253870cd32b1f8b066c8d9873776b30a3f26720f33468361dd78f8` for that asset. Its archive includes `llama-server.exe`, required DLLs, and an OpenMP license notice.

The upstream llama.cpp [MIT license](https://raw.githubusercontent.com/ggml-org/llama.cpp/master/LICENSE) is included at `licenses/llama.cpp/LICENSE`; third-party license files from the tested Linux build source tree are preserved under `licenses/llama.cpp/`. The Linux runtime depends on compatible system libraries, including glibc, libstdc++, OpenSSL 3, and OpenMP. The Windows runtime targets x64 CPU inference; it is not a CUDA build.
