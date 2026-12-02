# 规则和回归索引

## 功能模块

| 模块 | 使用者动作 | 入口 | 核心文件 | 回归测试 |
|---|---|---|---|---|
| M1 stop_glossary | 组合词条按业务域和有效期解析，再沿别名展开。 | `stop_glossary.service` | `src/detourbrief/stop_glossary/rewrite.py` `src/detourbrief/stop_glossary/contracts.py` | `tests/test_stop_glossary.py` |
| M2 detour_cards | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `detour_cards.service` | `src/detourbrief/detour_cards/retrieval.py` `src/detourbrief/detour_cards/contracts.py` | `tests/test_detour_cards.py` |
| M3 corridor_overlap | 按站序与经过路段覆盖选取改线图卡 | `corridor_overlap.service` | `src/detourbrief/corridor_overlap/decisions.py` `src/detourbrief/corridor_overlap/contracts.py` | `tests/test_corridor_overlap.py` |
| M4 live_notices | 同一公告家族优先当前有效且签发更近的图卡 | `live_notices.service` | `src/detourbrief/live_notices/decisions.py` `src/detourbrief/live_notices/contracts.py` | `tests/test_live_notices.py` |
| M5 poster_similarity | 图卡通行窗口已结束则不再推荐 | `poster_similarity.service` | `src/detourbrief/poster_similarity/decisions.py` `src/detourbrief/poster_similarity/contracts.py` | `tests/test_poster_similarity.py` |
| M6 corridor_balance | 按走廊分散图卡并扣除同向近重复 | `corridor_balance.service` | `src/detourbrief/corridor_balance/decisions.py` `src/detourbrief/corridor_balance/contracts.py` | `tests/test_corridor_balance.py` |
| M7 card_digest | 按交付门槛生成业务动作，附参考数据和诊断。 | `card_digest.service` | `src/detourbrief/card_digest/publication.py` `src/detourbrief/card_digest/contracts.py` | `tests/test_card_digest.py` |

## 边界回归

| 编号 | 业务边界 | 处理位置 | 测试 |
|---|---|---|---|
| TRAP-54 | 更新词条后下一次检索使用新展开。 | `src/detourbrief/stop_glossary/rewrite.py` | `tests/test_stop_glossary.py::TestBusinessRules::test_replacement_drops_previous_expansion` |
| TRAP-50 | 两个召回通道用名次合并，重复候选未重复占位。 | `src/detourbrief/detour_cards/retrieval.py` | `tests/test_detour_cards.py::TestBusinessRules::test_reciprocal_ranking` |
| TRAP-42 | 未来版本及撤回记录被排除。 | `src/detourbrief/detour_cards/retrieval.py` | `tests/test_detour_cards.py::TestBusinessRules::test_visibility_clock` |
| TRAP-43 | 没有可交付候选时给出空动作和原因。 | `src/detourbrief/card_digest/publication.py` | `tests/test_card_digest.py::TestBusinessRules::test_empty_decision` |
| TRAP-53 | 同条业务记录重放时其他写请求不会改写结果；重排在预期版本中确定。 | `src/detourbrief/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_request_does_not_inherit_previous_candidates` |
| TRAP-26 | 两个调用方不能用同一旧版本各自推进发布。 | `src/detourbrief/desk.py` | `tests/test_release_lifecycle.py::TestReleaseLifecycle::test_stale_revision_does_not_publish` |
| TRAP-14 | 同一批内重复业务键被一并隔离。 | `src/detourbrief/stop_glossary/service.py` | `tests/test_stop_glossary.py::TestBusinessRules::test_reject_duplicate_references` |
| TRAP-23 | 档期结束端点不能排入新任务。 | `src/detourbrief/poster_similarity/decisions.py` | `tests/test_poster_similarity.py::TestBusinessRules::test_exclusive_end` |
| THREAD-1 | 同 thread 只说“绕行”续查原站；词表改指后凭首屏独立站序召回当前图卡；空轮携带旧线索；较早 `at` 排除晚记录。 | `src/detourbrief/session_memory.py` `src/detourbrief/desk.py` `src/detourbrief/stop_glossary/rewrite.py` `src/detourbrief/journal.py` | `tests/test_session_thread.py` |
