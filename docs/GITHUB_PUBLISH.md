# GitHub 首次发布指南

以下命令适用于本项目当前目录（PowerShell）。

## 1) 初始化本地仓库

```powershell
git init
git add .
git commit -m "chore: initialize white-whale intel advisor"
```

## 2) 在 GitHub 创建空仓库

建议仓库名：`white-whale-intel-advisor`  
建议设置：Public 或 Private（按数据治理要求选择）。

## 3) 绑定远程并推送

```powershell
git branch -M main
git remote add origin https://github.com/<your-org-or-user>/white-whale-intel-advisor.git
git push -u origin main
```

## 4) 后续协作建议

- 使用分支开发：`feature/<topic>`、`fix/<topic>`
- 提交前至少执行：
  - `python -m intel_advisor.main --help`
  - `python -m intel_advisor.main test-mcp`
- 不提交运行产物与本地原始数据（已在 `.gitignore` 配置）

## 5) 可选：使用 GitHub CLI

若已安装 `gh`，可直接创建远程仓库并推送：

```powershell
gh repo create white-whale-intel-advisor --public --source . --remote origin --push
```
