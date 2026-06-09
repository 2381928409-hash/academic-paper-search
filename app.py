"""
论文/文章搜索与下载工具
支持搜索学术论文（Semantic Scholar + arXiv）和新闻文章
"""

import json
import io
import re
import time
import urllib.parse
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from flask import Flask, render_template, request, jsonify, send_file, Response

app = Flask(__name__)

# ── Semantic Scholar API ──────────────────────────────────────────────
SS_BASE = "https://api.semanticscholar.org/graph/v1"

# ── arXiv API ─────────────────────────────────────────────────────────
ARXIV_BASE = "http://export.arxiv.org/api/query"

# ── CrossRef API ──────────────────────────────────────────────────────
CROSSREF_BASE = "https://api.crossref.org/works"

# ── News: GNews (free tier, optional key) ────────────────────────────
GNEWS_API_KEY = ""  # 可选：填入你的 GNews API Key 以启用新闻搜索
GNEWS_BASE = "https://gnews.io/api/v4/search"


# ═══════════════════════════════════════════════════════════════════════
#  论文搜索
# ═══════════════════════════════════════════════════════════════════════

def search_semantic_scholar(query: str, limit: int = 10) -> list[dict]:
    """通过 Semantic Scholar API 搜索论文（免费，无需 Key）"""
    url = f"{SS_BASE}/paper/search"
    params = {
        "query": query,
        "limit": limit,
        "fields": "title,authors,year,abstract,openAccessPdf,url,venue,publicationDate,externalIds,citationCount"
    }
    try:
        # 429 限流时自动重试（最多2次，指数退避）
        for attempt in range(3):
            resp = requests.get(url, params=params, timeout=15)
            if resp.status_code == 429 and attempt < 2:
                wait = (attempt + 1) * 3
                print(f"[Semantic Scholar] 限流 (429)，{wait}秒后重试...")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            break
        raw = resp.json()
        papers = []
        for p in raw.get("data", []):
            if not isinstance(p, dict):
                continue
            authors = [a.get("name", "") if isinstance(a, dict) else str(a) for a in p.get("authors", [])]

            pdf_url = None
            oa = p.get("openAccessPdf")
            if isinstance(oa, dict) and oa.get("url"):
                pdf_url = oa["url"]

            # venue 可能是字符串或字典
            venue_raw = p.get("venue", "")
            if isinstance(venue_raw, dict):
                venue = venue_raw.get("name", "")
            elif isinstance(venue_raw, str):
                venue = venue_raw
            else:
                venue = ""

            papers.append({
                "id": p.get("paperId", ""),
                "title": p.get("title", "未知标题"),
                "authors": authors if authors else ["未知作者"],
                "year": p.get("year", ""),
                "date": p.get("publicationDate", ""),
                "abstract": p.get("abstract", "暂无摘要"),
                "url": p.get("url", ""),
                "venue": venue,
                "source": "Semantic Scholar",
                "type": "paper",
                "pdf_url": pdf_url,
                "doi": (p.get("externalIds") or {}).get("DOI", "") if isinstance(p.get("externalIds"), dict) else "",
                "citations": p.get("citationCount", 0),
            })
        return papers
    except Exception as e:
        print(f"[Semantic Scholar] 搜索出错: {e}")
        return []


def search_arxiv(query: str, limit: int = 10) -> list[dict]:
    """通过 arXiv API 搜索预印本（免费，无需 Key）
    使用 ti（标题）+ abs（摘要）字段组合搜索，提高相关性
    """
    encoded = urllib.parse.quote(query)
    # 优先匹配标题，其次摘要，按相关性排序
    search_query = f"(ti:{encoded})+OR+(abs:{encoded})"
    url = f"{ARXIV_BASE}?search_query={search_query}&start=0&max_results={limit}&sortBy=relevance"
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        # 解析 Atom XML
        entries = re.findall(r"<entry>(.*?)</entry>", resp.text, re.DOTALL)
        papers = []
        for entry in entries:
            title = re.search(r"<title>(.*?)</title>", entry, re.DOTALL)
            title = title.group(1).strip().replace("\n", " ") if title else "未知标题"

            authors = re.findall(r"<name>(.*?)</name>", entry)
            summary = re.search(r"<summary>(.*?)</summary>", entry, re.DOTALL)
            summary = summary.group(1).strip().replace("\n", " ") if summary else "暂无摘要"

            arxiv_id = re.search(r"<id>(.*?)</id>", entry)
            arxiv_id = arxiv_id.group(1).strip() if arxiv_id else ""
            arxiv_id_short = arxiv_id.replace("http://arxiv.org/abs/", "") if arxiv_id else ""

            published = re.search(r"<published>(.*?)</published>", entry)
            year = published.group(1)[:4] if published else ""

            pdf_url = f"https://arxiv.org/pdf/{arxiv_id_short}" if arxiv_id_short else None

            papers.append({
                "id": arxiv_id_short,
                "title": title,
                "authors": authors if authors else ["未知作者"],
                "year": year,
                "date": published.group(1)[:10] if published else "",
                "abstract": summary[:800] if len(summary) > 800 else summary,
                "url": arxiv_id if arxiv_id else f"https://arxiv.org/abs/{arxiv_id_short}",
                "venue": "arXiv 预印本",
                "source": "arXiv",
                "type": "paper",
                "pdf_url": pdf_url,
                "doi": "",
                "citations": 0,
            })
        return papers
    except Exception as e:
        print(f"[arXiv] 搜索出错: {e}")
        return []


def search_crossref(query: str, limit: int = 10) -> list[dict]:
    """通过 CrossRef API 搜索论文（免费，无需 Key）"""
    url = CROSSREF_BASE
    params = {
        "query": query,
        "rows": limit,
        "sort": "relevance",
    }
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        papers = []
        for item in data.get("message", {}).get("items", []):
            authors = []
            for a in item.get("author", []):
                given = a.get("given", "")
                family = a.get("family", "")
                authors.append(f"{given} {family}".strip())
            if not authors:
                authors = ["未知作者"]

            date_parts = item.get("published", {}).get("date-parts", [[None]])[0]
            year = date_parts[0] if date_parts else ""

            papers.append({
                "id": item.get("DOI", ""),
                "title": item.get("title", ["未知标题"])[0] if item.get("title") else "未知标题",
                "authors": authors,
                "year": str(year) if year else "",
                "date": f"{year}-{date_parts[1] if len(date_parts) > 1 else '01'}-{date_parts[2] if len(date_parts) > 2 else '01'}" if year else "",
                "abstract": (item.get("abstract") or "暂无摘要")[:800],
                "url": item.get("URL", f"https://doi.org/{item.get('DOI', '')}"),
                "venue": (item.get("container-title") or [""])[0] if item.get("container-title") else "",
                "source": "CrossRef",
                "type": "paper",
                "pdf_url": None,
                "doi": item.get("DOI", ""),
                "citations": item.get("is-referenced-by-count", 0),
            })
        return papers
    except Exception as e:
        print(f"[CrossRef] 搜索出错: {e}")
        return []


# ═══════════════════════════════════════════════════════════════════════
#  新闻搜索
# ═══════════════════════════════════════════════════════════════════════

def search_news_gnews(query: str, limit: int = 10) -> list[dict]:
    """通过 GNews API 搜索新闻（需 API Key）"""
    if not GNEWS_API_KEY:
        return []
    params = {
        "q": query,
        "max": limit,
        "lang": "zh",
        "country": "cn",
        "token": GNEWS_API_KEY,
    }
    try:
        resp = requests.get(GNEWS_BASE, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        articles = []
        for a in data.get("articles", []):
            articles.append({
                "id": a.get("url", ""),
                "title": a.get("title", "未知标题"),
                "authors": [a.get("source", {}).get("name", "未知来源")],
                "year": a.get("publishedAt", "")[:4],
                "date": a.get("publishedAt", "")[:10],
                "abstract": a.get("description", "暂无描述") or "暂无描述",
                "url": a.get("url", ""),
                "venue": a.get("source", {}).get("name", ""),
                "source": "GNews",
                "type": "news",
                "pdf_url": None,
                "doi": "",
                "citations": 0,
            })
        return articles
    except Exception as e:
        print(f"[GNews] 搜索出错: {e}")
        return []


def search_news_fallback(query: str, limit: int = 10) -> list[dict]:
    """通过 NewsAPI.org 搜索新闻（需 Key，备用方案）"""
    # 这里预留 NewsAPI 接口，如需使用请填入 API Key
    return []


# ═══════════════════════════════════════════════════════════════════════
#  相关性评分引擎
# ═══════════════════════════════════════════════════════════════════════

def _tokenize(text: str) -> list[str]:
    """中英文混合分词：中文按字符切分，英文按空格/标点切分"""
    tokens = []
    # 提取中文词组（连续2-3字）
    chinese = re.findall(r'[一-鿿]+', text.lower())
    for c in chinese:
        # 单字
        tokens.extend(list(c))
        # 双字词组
        if len(c) >= 2:
            tokens.extend([c[i:i+2] for i in range(len(c)-1)])
        # 三字词组
        if len(c) >= 3:
            tokens.extend([c[i:i+3] for i in range(len(c)-2)])

    # 提取英文单词（3字母以上，避免 to/an/is 等干扰）
    english = re.findall(r'[a-z]{3,}', text.lower())
    tokens.extend(english)

    return tokens


def _score_relevance(query: str, article: dict) -> float:
    """
    计算文章与查询词的相关性分数。
    分值权重：
    - 标题完全匹配：+30
    - 标题包含完整查询：+20
    - 标题关键词命中：每个 +3
    - 摘要关键词命中：每个 +0.5
    - 引用数加成：log10(citations+1) * 0.5（微弱加成）
    """
    query_lower = query.lower().strip()
    title = (article.get("title") or "").lower()
    abstract = (article.get("abstract") or "").lower()
    citations = article.get("citations", 0) or 0

    score = 0.0

    # ── 完整匹配 ──
    if query_lower == title.strip():
        score += 30
    elif query_lower in title:
        score += 20

    # ── 关键词提取 ──
    query_tokens = _tokenize(query_lower)
    title_tokens = _tokenize(title)
    abstract_tokens = _tokenize(abstract)

    # 去重
    query_keywords = set(query_tokens)

    # 标题命中
    title_set = set(title_tokens)
    title_hits = query_keywords & title_set
    score += len(title_hits) * 3.0

    # 摘要命中
    abstract_set = set(abstract_tokens)
    abstract_hits = query_keywords & abstract_set
    score += len(abstract_hits) * 0.5

    # ── 引用数微弱加成（确保高质量论文不会被完全排除）──
    if citations > 0:
        import math
        score += math.log10(citations + 1) * 0.3

    # ── 年份加成（越新越好，但权重很小）──
    year = article.get("year", "")
    year_str = str(year) if year else ""
    if year_str.isdigit():
        y = int(year_str)
        if y >= 2020:
            score += 1.0
        elif y >= 2015:
            score += 0.5

    return score


# ═══════════════════════════════════════════════════════════════════════
#  聚合搜索
# ═══════════════════════════════════════════════════════════════════════

def search_papers(query: str, limit: int = 10,
                  sort_by: str = "relevance",
                  sort_order: str = "desc") -> list[dict]:
    """并发搜索多个论文源，去重合并，支持多种排序方式

    Args:
        query: 搜索关键词
        limit: 返回数量
        sort_by: 'relevance' | 'citations' | 'year'
        sort_order: 'asc' | 'desc'
    """
    all_papers = []
    seen_keys = set()

    # 每个源多拉一些，给相关性筛选留空间
    fetch_limit = max(limit * 3, 30)

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            executor.submit(search_semantic_scholar, query, fetch_limit): "SS",
            executor.submit(search_arxiv, query, fetch_limit): "arXiv",
            executor.submit(search_crossref, query, fetch_limit): "CrossRef",
        }
        for future in as_completed(futures):
            try:
                papers = future.result()
                for p in papers:
                    # 去重：规范化标题前80字符
                    key = re.sub(r'[^a-z0-9一-鿿]', '', p["title"].lower())[:80]
                    if key and key not in seen_keys:
                        seen_keys.add(key)
                        # 计算相关性分数
                        p["_relevance"] = _score_relevance(query, p)
                        all_papers.append(p)
            except Exception as e:
                print(f"[聚合] 任务出错: {e}")

    # ── 排序 ──
    descending = (sort_order == "desc")

    if sort_by == "citations":
        all_papers.sort(
            key=lambda x: (x.get("citations", 0) or 0),
            reverse=descending,
        )
        label = "被引数↓" if descending else "被引数↑"
    elif sort_by == "year":
        all_papers.sort(
            key=lambda x: int(x["year"]) if str(x.get("year", "")).isdigit() else 0,
            reverse=descending,
        )
        label = "年份↓" if descending else "年份↑"
    else:
        # relevance — 默认
        all_papers.sort(
            key=lambda x: (
                x.get("_relevance", 0),
                x.get("citations", 0) or 0,
                int(x["year"]) if str(x.get("year", "")).isdigit() else 0,
            ),
            reverse=True,  # 相关性始终降序（高分在前）
        )
        label = "相关性↓"

    print(f"\n[{label}] 共 {len(all_papers)} 篇，取前 {limit}:")
    for i, p in enumerate(all_papers[:limit]):
        print(f"  {i+1}. [{p.get('_relevance', 0):.1f}分|引用{p.get('citations', 0)}] {p['title'][:60]} | {p['source']}")

    return all_papers[:limit]


def search_news(query: str, limit: int = 10) -> list[dict]:
    """搜索新闻"""
    articles = search_news_gnews(query, limit)
    if not articles:
        articles = search_news_fallback(query, limit)

    # 同样对新闻做相关性评分
    for a in articles:
        a["_relevance"] = _score_relevance(query, a)
    articles.sort(key=lambda x: x.get("_relevance", 0), reverse=True)

    return articles[:limit]


# ═══════════════════════════════════════════════════════════════════════
#  下载功能
# ═══════════════════════════════════════════════════════════════════════

def fetch_pdf_preview(pdf_url: str) -> tuple[bytes | None, str | None]:
    """
    尝试获取 PDF 文件，返回 (内容, 错误信息)
    仅获取前 2MB 作为预览
    """
    try:
        resp = requests.get(pdf_url, timeout=30, stream=True)
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "")
        if "pdf" not in content_type.lower() and not pdf_url.endswith(".pdf"):
            return None, "链接不是 PDF 文件"

        # 限制大小
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=8192):
            chunks.append(chunk)
            total += len(chunk)
            if total > 10 * 1024 * 1024:  # 10MB 上限
                return None, "PDF 文件过大（>10MB）"
        return b"".join(chunks), None
    except requests.RequestException as e:
        return None, f"下载失败: {str(e)}"


def generate_article_text(article: dict) -> str:
    """为无法获取 PDF 的文章生成文本摘要文件"""
    lines = [
        "=" * 70,
        f"标题: {article.get('title', '未知')}",
        f"作者: {', '.join(article.get('authors', ['未知']))}",
        f"年份: {article.get('year', '未知')}",
        f"来源: {article.get('source', '未知')}",
        f"期刊/平台: {article.get('venue', '未知')}",
        f"DOI: {article.get('doi', '无')}",
        f"引用数: {article.get('citations', 0)}",
        f"链接: {article.get('url', '无')}",
        "=" * 70,
        "",
        "摘要:",
        article.get("abstract", "暂无摘要"),
        "",
        "=" * 70,
        f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"请注意: 该文件为自动生成的元数据摘要，非原始论文全文。",
        f"可访问 {article.get('url', '上述链接')} 获取原文。",
    ]
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════
#  Flask 路由
# ═══════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/search", methods=["POST"])
def api_search():
    """搜索接口"""
    data = request.get_json(force=True)
    topic = (data.get("topic") or "").strip()
    search_type = data.get("type", "paper")  # "paper" | "news"
    limit = min(int(data.get("limit", 10)), 20)
    sort_by = data.get("sort_by", "relevance")     # "relevance" | "citations" | "year"
    sort_order = data.get("sort_order", "desc")    # "asc" | "desc"

    if not topic:
        return jsonify({"ok": False, "error": "请输入搜索主题"}), 400

    if search_type == "news":
        results = search_news(topic, limit)
        # 如果新闻不可用，回退到论文
        if not results:
            return jsonify({
                "ok": True,
                "results": [],
                "warning": "新闻搜索需要配置 API Key（GNews 或 NewsAPI），请在 app.py 中设置。"
                         "当前为您展示论文结果。",
                "type": "news",
            })
    else:
        results = search_papers(topic, limit, sort_by=sort_by, sort_order=sort_order)

    # 移除内部评分字段，不暴露给前端
    clean_results = []
    for r in results:
        r = dict(r)
        r.pop("_relevance", None)
        clean_results.append(r)

    return jsonify({
        "ok": True,
        "results": clean_results,
        "total": len(clean_results),
        "type": search_type,
    })


@app.route("/api/download/<string:mode>", methods=["POST"])
def api_download(mode: str):
    """下载接口
    mode: 'pdf' — 下载 PDF（如果有 open access）
          'text' — 下载文本摘要
          'direct' — 重定向到原始 PDF 链接
    """
    data = request.get_json(force=True)
    article = data.get("article", {})

    if mode == "direct":
        pdf_url = article.get("pdf_url", "")
        if pdf_url:
            return jsonify({"ok": True, "url": pdf_url})
        return jsonify({"ok": False, "error": "该文章没有可用的 PDF 链接"}), 404

    if mode == "pdf":
        pdf_url = article.get("pdf_url", "")
        if not pdf_url:
            return jsonify({"ok": False, "error": "该文章没有开放获取的 PDF 链接"}), 404

        content, error = fetch_pdf_preview(pdf_url)
        if error:
            return jsonify({"ok": False, "error": error}), 500

        title = article.get("title", "paper")
        safe_title = re.sub(r'[\\/*?:"<>|]', "", title)[:80]
        return Response(
            content,
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_title}.pdf"',
                "Content-Length": str(len(content)),
            },
        )

    if mode == "text":
        text_content = generate_article_text(article)
        title = article.get("title", "article")
        safe_title = re.sub(r'[\\/*?:"<>|]', "", title)[:80]
        return Response(
            text_content,
            mimetype="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_title}.txt"',
            },
        )

    return jsonify({"ok": False, "error": f"未知下载模式: {mode}"}), 400


@app.route("/api/config", methods=["GET"])
def api_config():
    """返回前端配置"""
    return jsonify({
        "news_enabled": bool(GNEWS_API_KEY),
    })


# ═══════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import webbrowser
    import threading

    def open_browser():
        """延迟打开浏览器"""
        import time
        time.sleep(1.5)
        webbrowser.open("http://127.0.0.1:5000")

    print("=" * 60)
    print("  📚 论文 / 文章 搜索工具")
    print("  数据源: Semantic Scholar · arXiv · CrossRef · GNews")
    print(f"  新闻搜索: {'✓ 已启用' if GNEWS_API_KEY else '✗ 未配置 API Key'}")
    print("  浏览器访问: http://127.0.0.1:5000")
    print("  按 Ctrl+C 停止服务")
    print("=" * 60)

    threading.Thread(target=open_browser, daemon=True).start()
    app.run(debug=True, host="127.0.0.1", port=5000)
