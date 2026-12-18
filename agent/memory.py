import re
import threading
from collections import defaultdict
from typing import Any


class _DListNode:
    """LRU Cache 專用的雙向鏈結串列節點"""

    def __init__(self, key: str = "", value: Any = None):
        self.key = key
        self.value = value
        self.prev: _DListNode | None = None
        self.next: _DListNode | None = None


class LRUCache:
    """手刻 Hash Map + 雙向鏈結串列 LRU 快取（查詢與寫入皆為 O(1)，支援執行緒安全）"""

    def __init__(self, capacity: int = 64):
        self._lock = threading.RLock()
        self.capacity = max(1, capacity)
        self.cache: dict[str, _DListNode] = {}
        # 哨兵節點（Dummy Head / Tail），消除邊界判斷
        self.head = _DListNode()
        self.tail = _DListNode()
        self.head.next = self.tail
        self.tail.prev = self.head

    def _remove_node(self, node: _DListNode):
        prev_node, next_node = node.prev, node.next
        if prev_node and next_node:
            prev_node.next = next_node
            next_node.prev = prev_node

    def _add_to_head(self, node: _DListNode):
        node.prev = self.head
        node.next = self.head.next
        if self.head.next:
            self.head.next.prev = node
        self.head.next = node

    def _move_to_head(self, node: _DListNode):
        self._remove_node(node)
        self._add_to_head(node)

    def get(self, key: str) -> Any | None:
        with self._lock:
            node = self.cache.get(key)
            if not node:
                return None
            self._move_to_head(node)
            return node.value

    def put(self, key: str, value: Any):
        with self._lock:
            node = self.cache.get(key)
            if node:
                node.value = value
                self._move_to_head(node)
                return

            new_node = _DListNode(key, value)
            self.cache[key] = new_node
            self._add_to_head(new_node)

            if len(self.cache) > self.capacity:
                lru_node = self.tail.prev
                if lru_node and lru_node is not self.head:
                    self._remove_node(lru_node)
                    del self.cache[lru_node.key]

    def __len__(self) -> int:
        with self._lock:
            return len(self.cache)


class CircularChatQueue:
    """固定容量的環狀佇列（Ring Buffer），維護最近 N 筆短期對話，寫入 O(1)"""

    def __init__(self, capacity: int = 12):
        self._lock = threading.RLock()
        self.capacity = max(1, capacity)
        self._buffer: list[dict[str, str] | None] = [None] * self.capacity
        self._head = 0
        self._size = 0

    def enqueue(self, role: str, content: str):
        with self._lock:
            write_idx = (self._head + self._size) % self.capacity
            self._buffer[write_idx] = {"role": role, "content": content}
            if self._size < self.capacity:
                self._size += 1
            else:
                # 佇列已滿，覆寫最舊資料並推進 head 指標
                self._head = (self._head + 1) % self.capacity

    def get_recent(self) -> list[dict[str, str]]:
        with self._lock:
            result = []
            for i in range(self._size):
                item = self._buffer[(self._head + i) % self.capacity]
                if item:
                    result.append(dict(item))
            return result

    def __len__(self) -> int:
        with self._lock:
            return self._size


class InvertedIndex:
    """工作階段倒排索引（記憶體內）：支援中英文 2-gram 切詞，檢索本次執行期間的對話紀錄（關閉程式即清除）"""

    def __init__(self):
        self._lock = threading.RLock()
        self._docs: list[str] = []
        self._index: dict[str, set[int]] = defaultdict(set)

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        text = text.lower()
        tokens: set[str] = set()
        # 擷取英文單字與數字（如 2330, tsmc）
        tokens.update(re.findall(r"[a-z0-9]+", text))
        # 中文 2-gram 切詞（不需額外安裝 jieba 即可準確匹配中文詞彙）
        cjk_runs = re.findall(r"[\u4e00-\u9fff]+", text)
        for run in cjk_runs:
            if len(run) == 1:
                tokens.add(run)
            else:
                for i in range(len(run) - 1):
                    tokens.add(run[i : i + 2])
        return tokens

    def add_document(self, text: str) -> int:
        with self._lock:
            doc_id = len(self._docs)
            self._docs.append(text)
            for token in self._tokenize(text):
                self._index[token].add(doc_id)
            return doc_id

    def search(self, query: str, top_k: int = 3) -> list[tuple[int, str]]:
        with self._lock:
            query_tokens = self._tokenize(query)
            if not query_tokens:
                return []

            scores: dict[int, int] = defaultdict(int)
            for token in query_tokens:
                for doc_id in self._index.get(token, ()):
                    scores[doc_id] += 1

            # 分數相同時優先回傳較新的紀錄（doc_id 較大）
            ranked = sorted(scores.items(), key=lambda x: (x[1], x[0]), reverse=True)[:top_k]
            return [(score, self._docs[doc_id]) for doc_id, score in ranked]

    @property
    def doc_count(self) -> int:
        with self._lock:
            return len(self._docs)

    @property
    def term_count(self) -> int:
        with self._lock:
            return len(self._index)


class MemoryManager:
    """整合本次工作階段之快取、近期對話與倒排檢索（皆存於記憶體內，關閉程式後清除）"""

    def __init__(self):
        self.lru_cache = LRUCache(capacity=64)
        self.short_term = CircularChatQueue(capacity=10)
        self.inverted_index = InvertedIndex()

    def record_turn(self, role: str, text: str):
        self.short_term.enqueue(role, text)
        self.inverted_index.add_document(f"[{role}] {text}")
