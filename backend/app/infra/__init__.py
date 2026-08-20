"""infra 模块：基础设施层。

M1 将在此实现：
- config  : 配置加载（.env + pydantic-settings）
- db      : 异步 SQLite（aiosqlite）+ 表结构初始化
- llm     : OpenAI 协议兼容客户端（DeepSeek chat/reasoner）
- search  : 搜索适配器（duckduckgo / serper）
- fetch   : 网页抓取 + 正文提取（httpx + beautifulsoup4）
- embedding: 向量化（OpenAI 兼容接口）
"""
