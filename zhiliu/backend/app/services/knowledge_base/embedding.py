"""Embedding 服务
数据流：文本 → SentenceTransformer(bge-m3, CUDA FP16) → L2 归一化向量
数据形状：embed_texts(['你好']) → [[0.012, -0.034, ...]]（1024 维，bge-m3）
口径：bge-small-zh 系列 query 需要检索指令前缀，bge-m3 不需要（自动按模型名分支）
"""
import os
import threading

import torch
from sentence_transformers import SentenceTransformer
from app.config import EMBEDDING_MODEL

# 模型已在本地缓存（部署镜像预载）；在线模式会逐文件 HEAD hf 站点，网络差时每次加载卡几十秒
os.environ.setdefault("HF_HUB_OFFLINE", "1")

_model = None
_model_lock = threading.Lock()  # 并行检索多线程同时首调 get_model，必须串行化初始化
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"  # 3050 走 GPU，没卡自动回退

# bge-small-zh-v1.5 官方要求 query 加检索前缀；bge-m3 无此要求
BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
_USE_INSTRUCTION = "bge-small" in EMBEDDING_MODEL.lower()


def get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:  # 双检锁：等锁期间别的线程可能已建好
                m = SentenceTransformer(EMBEDDING_MODEL, device=DEVICE)
                if DEVICE == "cuda":
                    # FP16 省显存提吞吐；个别算子不支持时回退 FP32（encode 一次探活）
                    try:
                        m.half()
                        m.encode("探活", normalize_embeddings=True)
                    except Exception:
                        m.float()
                _model = m
    return _model


def embed_text(text: str) -> list[float]:
    """单条文本向量化（文档入库用，不加前缀）"""
    model = get_model()
    return model.encode(text, normalize_embeddings=True).tolist()


def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量文本向量化——批量推理是 GPU 的主场（文档入库用，不加前缀）"""
    model = get_model()
    return model.encode(texts, normalize_embeddings=True, batch_size=32).tolist()


def embed_query(text: str) -> list[float]:
    """查询向量化（检索用；仅 bge-small 系列加检索指令前缀）"""
    model = get_model()
    q = (BGE_QUERY_INSTRUCTION + text) if _USE_INSTRUCTION else text
    return model.encode(q, normalize_embeddings=True).tolist()
