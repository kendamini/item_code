# 模型放置说明

本目录用于在**本地**放置 VRM 模型，模型文件不随 Git 仓库分发（见 `.gitignore` 中的 `models/*.vrm`）。

## 放置方式

将角色模型放到：

```text
models/whale-girl.vrm
```

然后启动服务：

```bash
python server/app.py
```

打开 `http://127.0.0.1:8787` 即可加载。

## 为什么要手动放置

`whale-girl.vrm` 的 VRM 元数据为：

```text
avatarPermission: onlyAuthor
commercialUsage: personalNonProfit
allowRedistribution: false
modification: prohibited
creditNotation: required
```

该模型**不允许再分发**，因此不能提交到公开仓库，只能在本机演示时自行放置。

## 更换模型

1. 准备一个已获授权、允许再分发的 VRM 1.0 模型。
2. 覆盖 `models/whale-girl.vrm`（或修改 `web/js/app.js` 中 `loadVRM()` 的 `url`）。
3. 在根目录 `CREDITS.md` 中补充新模型的作者、来源与许可证。

## 常见问题

- 页面提示「VRM 加载失败」且控制台出现 404：确认文件名是 `whale-girl.vrm` 且放在本目录。
- 模型加载超时：文件较大（约 27 MB），可检查磁盘/浏览器缓存后刷新；页面会自动重试一次。
