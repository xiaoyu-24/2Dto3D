# 3D 成品分屏审核与修订实施计划

目标是让审核人从原图和模型定位到逐项复核，再集中提交修订或入库。FastAPI 与 MySQL 使用独立决定表，React 从原始校验和当前修订的决定生成视图。

## 数据与接口

- [x] 在 `backend/tests/test_version_drawing_unit.py` 和 `backend/tests/test_library_api_and_deletion.py` 先断言 `manual_pending == 0`、`manual_confirmed == 1` 与原始验证全量相等。以 `test_external_research_migration.py` 的临时库验证 018、019 往返。运行 `docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -q -p no:cacheprovider tests/test_version_drawing_unit.py tests/test_library_api_and_deletion.py tests/test_external_research_migration.py`，记录缺失字段和迁移失败。
- [x] 在 `backend/migrations/versions/019_version_item_review.py` 创建联合主键和外键。在 `backend/app/item_reviews.py` 用发布标识过滤决定并汇总，`backend/app/m2_versions.py` 锁版本后执行 PUT 或 DELETE，`backend/app/library.py` 复用汇总。重跑上面的命令，核对 403、404、409 及统计保护。

## 清单与修订

- [x] 先运行 `node --test frontend/tests/reviewLinkage.test.mjs` 复现判断项、观测项和手写意见问题。在 `frontend/src/reviewLinkage.ts` 集中处理筛选、说明和自动内容归属，再跑同一组测试。
- [x] `frontend/src/PreviewModal.tsx`、`frontend/src/ManualItemGroups.tsx` 和 `frontend/src/style.css` 实现全宽面板、分隔条、逐项操作和居中修订。`frontend/src/api.ts`、`frontend/src/Versions.tsx` 和 `frontend/src/LibraryPanel.tsx` 同步进度。运行 `npm --prefix frontend run build`，要求退出码为 0。
- [x] 使用隔离 MySQL 测试库和本地 API，执行容器回归，并在 Playwright `channel="msedge"` 下覆盖三角色、三种视口、附件及重跑、入库、离线 HTML。截图和命令结果放在 `output/playwright/`，同步 `docs/architecture-and-handoff.md` 中的 API 与迁移约定。
