import os
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"

import hashlib
import json
import re

import chromadb
from chromadb.utils import embedding_functions

from app.config import BASE_DIR

KB_DIR = BASE_DIR / "data" / "kb"
CHROMA_DIR = BASE_DIR / "data" / "chroma"
EMBEDDING_MODEL_NAME = "BAAI/bge-small-zh-v1.5"

COLLECTION_NAME = "lab_kb"
CHUNK_SIZE = 420
CHUNK_OVERLAP = 60
DEFAULT_TOP_K = 5
# Chroma 的 cosine 距离是 1 - 余弦相似度；这里直接用余弦相似度做阈值。
DEFAULT_SCORE_THRESHOLD = 0.5
# 低分结果的二次校验：向量分数不高、且和问题几乎没有字面重合时，判为无命中。
LOW_SCORE_GUARD = 0.65
MIN_LEXICAL_OVERLAP = 0.2

_collection = None
_embedding_fn = None


def get_embedding_fn():
    global _embedding_fn
    if _embedding_fn is not None:
        return _embedding_fn
    _embedding_fn = embedding_functions.SentenceTransformerEmbeddingFunction(
        model_name=EMBEDDING_MODEL_NAME
    )
    return _embedding_fn


def _file_manifest() -> dict:
    """记录知识库文件的哈希，文件变化时触发重建索引。"""
    manifest = {}
    for path in sorted(KB_DIR.glob("*.md")):
        manifest[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def _split_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list:
    """按 Markdown 标题和段落切块，尽量不把一句话切断。"""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        return []

    sections = re.split(r"(?=^#{1,3}\s)", text, flags=re.MULTILINE)
    chunks = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", section) if p.strip()]
        current = ""
        for paragraph in paragraphs:
            # 单段超过 chunk_size 时硬切，并保留 overlap 个字符做上下文
            while len(paragraph) > chunk_size:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(paragraph[:chunk_size])
                paragraph = paragraph[chunk_size - overlap:]
            candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
            if len(candidate) <= chunk_size:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = paragraph
        if current:
            chunks.append(current)

    result = []
    seen = set()
    for chunk in chunks:
        chunk = chunk.strip()
        if len(chunk) < 20 or chunk in seen:
            continue
        seen.add(chunk)
        result.append(chunk)
    return result


def _char_bigrams(text: str) -> set:
    text = re.sub(r"[\s\W_]+", "", text or "")
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _lexical_overlap(query: str, content: str) -> float:
    """问题与片段的字面重合度，用来兜底低分检索结果。"""
    query_bigrams = _char_bigrams(query)
    if not query_bigrams:
        return 0.0
    content_bigrams = _char_bigrams(content)
    return len(query_bigrams & content_bigrams) / len(query_bigrams)


def _index_documents(col) -> int:
    ids, docs, metas = [], [], []
    for path in sorted(KB_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            continue
        for index, chunk in enumerate(_split_text(text)):
            ids.append(f"{path.stem}-{index}")
            docs.append(chunk)
            metas.append({"source": path.name, "chunk_index": index})
    if docs:
        col.add(ids=ids, documents=docs, metadatas=metas)
    return len(docs)


def get_collection():
    """初始化向量库；知识库文件变化时自动重建索引。"""
    global _collection
    if _collection is not None:
        return _collection

    KB_DIR.mkdir(parents=True, exist_ok=True)
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    embedding_fn = get_embedding_fn()

    manifest = _file_manifest()
    manifest_path = CHROMA_DIR / "kb_manifest.json"
    old_manifest = {}
    if manifest_path.exists():
        try:
            old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            old_manifest = {}

    col = None
    try:
        col = client.get_collection(name=COLLECTION_NAME, embedding_function=embedding_fn)
    except Exception:
        # 集合不存在，或旧集合的 embedding function 与新配置冲突
        col = None

    need_rebuild = col is None or col.count() == 0 or manifest != old_manifest
    if need_rebuild:
        if col is not None:
            try:
                client.delete_collection(name=COLLECTION_NAME)
            except Exception:
                pass
        col = client.create_collection(
            name=COLLECTION_NAME,
            embedding_function=embedding_fn,
            configuration={"hnsw": {"space": "cosine"}},
        )
        _index_documents(col)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    _collection = col
    return col


def warmup():
    """启动时初始化向量库并预热一次查询。"""
    col = get_collection()
    if col.count() > 0:
        col.query(query_texts=["预热"], n_results=1)


def search(
    query: str,
    top_k: int = DEFAULT_TOP_K,
    threshold: float = DEFAULT_SCORE_THRESHOLD,
    use_lexical_guard: bool = True,
    score_mode: str = "cosine",
) -> list:
    """检索知识库，返回带来源的结构化结果。

    score_mode="legacy" / use_lexical_guard=False 只用于评测里的旧版对比，
    生产默认仍是 cosine + 字面兜底。
    """
    col = get_collection()
    if col.count() == 0:
        return []

    n_results = max(1, min(int(top_k), col.count()))
    res = col.query(query_texts=[query], n_results=n_results)
    ids = (res.get("ids") or [[]])[0]
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    distances = (res.get("distances") or [[]])[0]

    results = []
    for doc_id, doc, meta, distance in zip(ids, docs, metas, distances):
        distance = float(distance)
        if score_mode == "legacy":
            # 旧版口径：1/(1+距离)，阈值 0.5 实际上几乎不过滤
            score = 1.0 / (1.0 + distance)
        else:
            # 集合使用 cosine 空间，distance = 1 - cosine_similarity
            score = 1.0 - distance
        if score < threshold:
            continue
        meta = meta or {}
        results.append(
            {
                "id": doc_id,
                "source": meta.get("source") or "",
                "chunk_index": meta.get("chunk_index"),
                "content": doc,
                "score": round(score, 4),
            }
        )
    results.sort(key=lambda item: item["score"], reverse=True)

    # 低分 + 几乎没有字面重合：大概率是无关问题，直接按无命中处理
    if use_lexical_guard and results and results[0]["score"] < LOW_SCORE_GUARD:
        if _lexical_overlap(query, results[0]["content"]) < MIN_LEXICAL_OVERLAP:
            return []
    return results


def search_text(
    query: str,
    top_k: int = DEFAULT_TOP_K,
    threshold: float = DEFAULT_SCORE_THRESHOLD,
) -> str:
    """兼容旧调用：把检索结果拼成纯文本。"""
    results = search(query=query, top_k=top_k, threshold=threshold)
    if not results:
        return ""
    parts = []
    for index, item in enumerate(results, start=1):
        parts.append(f"[资料{index}] 来源：{item['source']}\n{item['content']}")
    return "\n\n".join(parts)
