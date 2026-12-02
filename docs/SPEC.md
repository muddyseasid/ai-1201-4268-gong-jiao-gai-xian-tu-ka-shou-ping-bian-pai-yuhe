# 公交改线图卡首屏编排接口与数据契约

站名词表 → 改线图卡与走廊召回 → 失效公告 → 去重后首屏。同一查询固定读一个 SQLite 版本。配置表不变时，发布复用之前的模块版本；倒排只复制原有效切片并替换受影响的键。

## 业务请求

- `POST /api/arrange-cards` 接受 `query`、`scope`、`limit`、`facts` 及可选 `thread`。`query` 最长 480 个字符，结果量上限 20。样本业务字段为 `commute_stops`, `notice_at`, `commute_at`, `desired_stop_count`, `min_leg_count`, `max_review_age`。
- `POST /api/releases` 接受 `command`、`expected`、`reason`、按模块传递的 `operations`、`withdrawals` 或独立 `restore`。每项变更全量替换同键记录，`{"ref":"物料标识","delete":true}` 删除原记录。相同命令重试返回原回执；以同一标识提交不同内容返回 409。
- `GET /api/status` 返回已提交的版本号、当前模块摘要和最近 15 次发布。每条查询也记录版本、请求者和结果数量。有效期及窗口为 `[starts, ends)`，时间字段按 UTC 秒处理，样本用独立重放时钟。
- 结果信用度与候选筛选属于业务规则。主要文本通道以标题、别名和原文的命中权重结合当前可见集合的逆文档频率打分；另一条按业务字段独立召回。秩融合对每路第 r 位累加 `权重 / (常数 + r)`，同分按记录号。窗口、权限、禁用和版本条件仍能淘汰命中项。

## 同一会话的续查（thread）

`thread` 是同一 `actor + thread + scope` 下的会话标识（字符集与业务键相同）。每轮查询把**首屏已交付图卡所证明的原站锚点**写成线索：用户说出的站点词、图卡 `stops` 规范站序与 `location_code`，线索以 JSON 存入 `lookups.clue`，并只读取 `search_at <= 查询时刻` 的最近一轮——补查较早时段时不会借用晚于查询时刻的会话记录。

- 后续轮次只说“绕行”这类省略站点的话时，续查把线索中的站点词并入文本召回词，并在请求未显式给出 `facts.commute_stops` 时用线索站序驱动业务域独立召回与走廊覆盖门槛；锚点独立于词表别名展开，所以词表更新使旧别名改指别处后，续查仍按当前发布版本召回原站**当前有效**的图卡。
- 与线索无关的新说法（引入新站点内容）按全新查询处理，不被旧锚点绑定。
- 中间一轮查空（`result` 为空、`context.decision` 为 `arrange-cards_no_action`）时原样携带上一轮线索，空轮不覆盖站点记忆；下一轮仍能接上此前查到的站点。
- 会话锚点只补充召回与排序，不绕过任何既有淘汰规则：图卡 `starts/ends`、公告窗口、撤回登记、测量约束与发布门槛照常生效，晚于查询时刻的记录不参与召回。
- 响应 `context.session` 给出本轮是否判定为续查、使用的锚点词与站序等诊断；内部线索字段 `remember` 不进入响应。跨进程（CLI 与 HTTP 共用同一 SQLite 台账）的会话记忆同样生效。

## 发布表字段

| 模块表 | 职责 | 字段 |
|---|---|---|
| `stop_glossary` | 组合词条按业务域和有效期解析，再沿别名展开。 | `form`, `expansions`, `scope`, `priority` |
| `detour_cards` | 维护倒排索引，并把业务域的独立召回与词语召回做秩融合。 | `label`, `group`, `field`, `keywords`, `location_code`, `quality`, `stops`, `notice_family`, `issued_at`, `notice_from`, `notice_to`, `affected_stops`, `walking_extension`, `signage_age`, `leg_count`, `old_stop_gap`, `agency_followers`, `loop_length`, `alert_lag`, `field_review_age`, `revised_segments`, `live_priority`, `headway_delta`, `running_time`, `remaining_service`, `sign_deploy`, `direction_match`, `duplicate_load`, `area_spread`, `patch_age` |
| `corridor_overlap` | 按站序与经过路段覆盖选取改线图卡 | `tags`, `minimum`, `boost` |
| `live_notices` | 同一公告家族优先当前有效且签发更近的图卡 | `field`, `ceiling`, `tenure` |
| `poster_similarity` | 图卡通行窗口已结束则不再推荐 | `start_field`, `end_field`, `span`, `cutoff` |
| `corridor_balance` | 按走廊分散图卡并扣除同向近重复 | `cap`, `strength`, `near` |
| `card_digest` | 按交付门槛生成业务动作，附参考数据和诊断。 | `group_cap`, `min_score` |

## 异常与恢复

单行时间区间倒置、重复业务键、已删除记录重复删或同一作用域内规则重叠时，发布回执登记原因码，保留同批其他有效变更。
通过 `restore` 指向已提交版本，系统提交一个新的发布号。撤回登记及当前的权限或禁用表继续生效，可由发布者单独调整。
查询降级统一由相同业务路径输出。无匹配时 `result` 为空，`context.decision` 返回带 `no_action` 的结论。
