"""
HiDream ComfyUI Workflow Builders
"""
import uuid

def build_hidream_workflow(
    prompt: str,
    width: int,
    height: int,
    seed: int,
    negative_prompt: str | None = None
):
    """Build standard HiDream workflow"""
    neg = negative_prompt or "blurry, low quality"
    return {
        "input": {
            "workflow": {
                "54": {
                    "class_type": "QuadrupleCLIPLoader",
                    "inputs": {
                        "clip_name1": "clip_l_hidream.safetensors",
                        "clip_name2": "clip_g_hidream.safetensors",
                        "clip_name3": "t5xxl_fp8_e4m3fn_scaled.safetensors",
                        "clip_name4": "llama_3.1_8b_instruct_fp8_scaled.safetensors",
                    }
                },
                "55": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": "ae.safetensors"}
                },
                "69": {
                    "class_type": "UNETLoader",
                    "inputs": {
                        "unet_name": "hidream_i1_full_fp16.safetensors",
                        "weight_dtype": "default",
                    }
                },
                "70": {
                    "class_type": "ModelSamplingSD3",
                    "inputs": {"shift": 3.0, "model": ["69", 0]}
                },
                "16": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": prompt, "clip": ["54", 0]}
                },
                "40": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {
                        "text": neg,
                        "clip": ["54", 0]
                    }
                },
                "53": {
                    "class_type": "EmptySD3LatentImage",
                    "inputs": {
                        "width": width,
                        "height": height,
                        "batch_size": 1
                    }
                },
                "3": {
                    "class_type": "KSampler",
                    "inputs": {
                        "seed": seed,
                        "steps": 30,
                        "cfg": 5,
                        "sampler_name": "euler",
                        "scheduler": "simple",
                        "denoise": 1,
                        "model": ["70", 0],
                        "positive": ["16", 0],
                        "negative": ["40", 0],
                        "latent_image": ["53", 0],
                    }
                },
                "8": {
                    "class_type": "VAEDecode",
                    "inputs": {"samples": ["3", 0], "vae": ["55", 0]}
                },
                "9": {
                    "class_type": "SaveImage",
                    "inputs": {
                        "filename_prefix": f"gist_{uuid.uuid4().hex[:6]}",
                        "images": ["8", 0],
                    }
                },
            }
        }
    }
