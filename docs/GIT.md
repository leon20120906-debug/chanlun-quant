# Git 同步、检查与回退

正式仓库为 [leon20120906-debug/chanlun-quant](https://github.com/leon20120906-debug/chanlun-quant)，默认分支为 `main`。请在单独的 Git 工作目录更新和验证。直接解压的源码目录通常没有 Git 历史，保留原目录后重新克隆即可。

## 首次获取和后续更新

```powershell
git clone https://github.com/leon20120906-debug/chanlun-quant.git
cd chanlun-quant
git remote -v
git status -sb
git log -1 --oneline
```

已有克隆先运行 `git status -sb`。有未保存的改动时，先在自己的分支保存或另建工作副本。干净的工作树按以下步骤更新。

```powershell
git switch main
git fetch origin
git log --oneline HEAD..origin/main
git pull --ff-only origin main
python scripts/verify_clone.py --require-tracked
```

快进失败时先对照 `git log --left-right HEAD...origin/main`，保留双方历史。仓库按原字节保存规则文件，整库换行转换会改变运行指纹。

## 提交变更

```powershell
git switch -c fix/center-display
git status -sb
git diff --stat
git add -- docs/GIT.md
git diff --cached --stat
git diff --cached --check
git diff --cached
git commit -m "docs(git): clarify update and rollback"
git push -u origin fix/center-display
```

按实际任务替换分支名、暂存路径和说明。使用 GitHub Pull Request 查看差异和 CI 结果。提交前检查新文件以及每个待提交的配置项。已有文件即使后来被忽略，仍会受 Git 跟踪。

```powershell
git check-ignore -v config/telegram.local.json rust_core/config/mt5_sync.local.json
git ls-files -- "*.local.json" "*.pyd" "*.ex5" "*.exe" "var/*" "artifacts/*"
```

只发布源码、脱敏模板、规则文档和必要回归样本。账户、令牌、持仓、本地终端路径、行情缓存、运行日志、确认回执、断点、编译产物和旧源码备份留在本机。源码清单按发布时点记录，后续发布前按暂存内容运行 `python scripts/source_manifest.py`，再暂存 `release/CORE_MANIFEST.json`。

## 升级运行环境

先在独立目录验证。保留原安装、模板及上次成功发布的整套记录，更新时不要混合两个版本的程序和状态。Git 拉取只更新仓库文件。Rust 源码变化后重新构建，指标变化后将配套 MQ5 和 MQH 同步到目标终端，再用 MetaEditor 编译、重新加载。原启动入口会检查规则版本、来源和确认记录。规则指纹变化可能触发完整历史重算。

## 回退

查看上一版可使用独立工作树。下面的提交号是 V51 历史基线。

```powershell
git worktree add --detach ../chanlun-quant-v51 5c233814f2a2791f31ab6534ec74a287f2d77437
```

撤销已共享的提交用 `git revert <提交号>`，多条提交按新到旧依次撤销。在新分支验证后通过 PR 合入。Git 不会恢复券商数据、终端安装目录或交易状态。切换运行版本前核对同版输入与成功回执，不手改旧断点版本，不强制推送。
