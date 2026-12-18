from collections import defaultdict, deque
from typing import Any


class DAGPlanner:
    """利用鄰接串列與 Kahn's Algorithm 確保複合指令的嚴格執行順序"""

    @staticmethod
    def topological_sort(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        tasks 格式範例：
        [
            {"id": "t1", "tool": "organize_files", "args": {...}, "depends_on": []},
            {"id": "t2", "tool": "open_app", "args": {...}, "depends_on": ["t1"]}
        ]
        """
        if not tasks:
            return []

        normalized_tasks: list[dict[str, Any]] = []
        task_map: dict[str, dict[str, Any]] = {}
        for idx, raw_task in enumerate(tasks):
            if not isinstance(raw_task, dict):
                raise ValueError("任務清單格式錯誤：每個任務必須為字典物件。")
            tid = str(raw_task.get("id") or f"t{idx + 1}")
            if tid in task_map:
                raise ValueError(f"偵測到重複的任務 ID：{tid}")
            task = dict(raw_task)
            task["id"] = tid
            normalized_tasks.append(task)
            task_map[tid] = task

        adj_list: dict[str, list[str]] = defaultdict(list)
        in_degree: dict[str, int] = {t["id"]: 0 for t in normalized_tasks}

        # 建立有向邊：前置任務 dep -> 當前任務 tid（並去除重複相依邊）
        for task in normalized_tasks:
            tid = task["id"]
            raw_deps = task.get("depends_on") or []
            if isinstance(raw_deps, str):
                raw_deps = [raw_deps]
            seen_deps = set()
            for dep in raw_deps:
                dep_id = str(dep)
                if dep_id in task_map and dep_id not in seen_deps:
                    seen_deps.add(dep_id)
                    adj_list[dep_id].append(tid)
                    in_degree[tid] += 1

        # 將所有入度為 0 的節點加入佇列
        queue = deque([tid for tid, deg in in_degree.items() if deg == 0])
        ordered_tasks: list[dict[str, Any]] = []

        while queue:
            current_id = queue.popleft()
            ordered_tasks.append(task_map[current_id])

            for neighbor in adj_list[current_id]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        # 若排序後節點數少於總任務數，代表存在循環相依（Cycle）
        if len(ordered_tasks) != len(normalized_tasks):
            raise ValueError("偵測到指令循環相依（Cycle Detected），已中止排程以避免死鎖。")

        return ordered_tasks
