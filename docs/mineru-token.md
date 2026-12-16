---
title: 換 MinerU token
date_created: 2026-12-16
status: accepted
kind: operations
summary: "token 在審核台換；驗證通過才寫進 .env，下一次解析生效；.env.sops 要另外 seal。"
---

# 換 MinerU token

## 怎麼換

1. 去 MinerU 官網產生新的 token。
2. 開審核台（`:9710`），拉到最下面的「MinerU token」，貼上，按「驗證並儲存」。
3. 看到「驗證通過，已儲存」就好了。之前因 token 被拒而失敗的文件，按「放回收件匣」再解析一次。
4. 在 dker 的 `/opt/stacks` 用那邊的 `secrets.sh seal`，提交 `rag_acoustic/.env.sops`。

## 畫面上的訊息

| 訊息 | 意思 | 要做什麼 |
|---|---|---|
| token 過期或無效，請更換 | MinerU 回 401。兩種情形回應一樣，分不出來 | 重新產生、重貼 |
| 連不上 MinerU | 網路或 MinerU 掛了 | 晚點再試，舊值沒動 |
| 看不懂的內容（HTTP …，代碼 …） | MinerU 改了回應格式 | 舊值沒動；把狀態碼與代碼拿來查 |

驗證方式是查一個不存在的批次
（`GET /api/v4/extract-results/batch/00000000-…`），不建立工作、不耗額度。

## 為什麼不用重建容器

解析是 `parse-only.py` 用 `docker exec` 進 LightRAG 容器跑的，它每次從 `.env` 讀
token，經 `--env-file` 帶進那一次執行。所以有解析在跑時也能換：跑著的那些用舊值，
還沒開始的用新值。

兩個地方仍是舊值，直到容器下次重建（`docker compose up -d`，例如下次部署或開機）：

- **LightRAG 容器自己的環境變數。** 只有 LightRAG 自己決定重新解析時才會用到
  （`/scan` 時快取失效，或從 `:9621` 直接上傳 PDF）。審核台這條路不會。
- **kbapi 容器裡的 `/app/.env`。** 它是單一檔案掛載，原子寫入換掉檔案之後容器
  看到的還是舊檔。kbapi 不用 MinerU token。

## 換完之後每日檢查可能亮紅燈

`deploy-stack.py freshness` 問 compose 哪些容器需要重建，而 compose 會把 `env_file`
的內容算進去。所以換完 token，`lightrag` 容器很可能被列為「設定與現在的 compose
不符」，那一盞是擋流程的紅。這是依 `deploy-stack.py` 的說明推的，**還沒在實機驗過**。

消掉它：沒有抽取在跑時，在 stack 目錄執行 `docker compose up -d lightrag`
（LightRAG 會重啟，查詢暫時打不到）。審核台不替你做這件事。

## `.env.sops` 沒跟上怎麼辦

審核台**不替你加密、不提交**：`.env.sops` 屬於 `/opt/stacks` repo，讓一個沒有登入的
網頁去寫它、跑 git，風險大於好處。做法是提醒：

- `.env` 的修改時間比 `.env.sops` 新時，欄位下面會顯示要執行的指令。這只是看時間，
  不比對內容。
- `/opt/stacks` 的 pre-commit 跑 `secrets.sh check`，下次在那邊提交時會擋下過期的
  加密副本。那是「有提交才會響」。

沒做第 4 步的後果：用 `secrets.sh open` 重建機器時會拿到舊 token，要再換一次。
