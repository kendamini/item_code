# 署名与资产授权说明（CREDITS）

本项目代码以 MIT License 发布，详见 [LICENSE](LICENSE)。第三方组件与角色模型的权利归各自作者所有。

## 第三方库

| 组件 | 版本 | 许可证 | 说明 |
| --- | --- | --- | --- |
| three.js | r170 | MIT | 3D 渲染基础库，见 `vendor/THREE-LICENSE.txt` |
| @pixiv/three-vrm | — | MIT | VRM 1.0 加载与表情/骨骼驱动，见 `vendor/three-vrm-LICENSE.txt` |
| GLTFLoader / BufferGeometryUtils | 随 three r170 分发 | MIT | glTF/VRM 加载工具 |

## 角色模型 `models/whale-girl.vrm`

- **不随仓库分发**，已在 `.gitignore` 中排除；仅用于本机个人演示。
- 原模型 VRM 元数据：

```text
name: 鲸鱼娘
avatarPermission: onlyAuthor
commercialUsage: personalNonProfit
allowRedistribution: false
modification: prohibited
creditNotation: required
```

- 署名要求：creditNotation = required，署名按原素材包名称「鲸鱼娘」。
- 请勿公开部署、再分发、修改或商用该模型文件。需要公开演示时，请换成明确允许再分发的模型，并在此处补充其来源、作者与许可证。

## 其他本地素材

- `建模/` 目录与 `鲸鱼娘模型文件，含工作台.rar` 为本地原始素材，均不纳入 Git 仓库。
- `preview.png` / `preview-talk.png` 为本项目界面截图。
