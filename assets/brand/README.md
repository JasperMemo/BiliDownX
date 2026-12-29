# Kilidown 品牌设计规范

**第三版定稿 · 2026-12-29**　适用于项目主页、应用图标和网页界面。

![Kilidown 深浅底标志、图标尺寸与导航栏示例](preview.png)

## 标志与命名

产品名统一写作 **Kilidown**。名称中的 K 来自 OKK 摄制组，延续团队改造 Bilidown 的项目来历。对外介绍可用「Kilidown 是一款支持 B 站视频下载的独立工具」。

- 圆头 K 是主轮廓，右下笔弯成向下箭头，把名称和下载功能合在一个符号里。
- 右上角保留一颗珊瑚粉四角星，呼应摄制组原标。蓝紫渐变让产品拥有自己的配色。
- 平台名称放在功能说明中。不要添加电视外框、双天线、平台官方标志，也不要复刻摄制组的双 K、摄像机框和云朵组合。

## 选用文件

| 文件 | 用途 | 尺寸 |
| --- | --- | --- |
| [kilidown.svg](kilidown.svg) | 浅色背景横版标志 | 比例 441∶100，导航栏建议高 32–40 px |
| [kilidown-dark.svg](kilidown-dark.svg) | 深色背景横版标志 | 与浅色版等大 |
| [icon.svg](icon.svg) | 头像、启动器、窄栏 | 透明方形，建议至少 16 px |
| [icon.png](icon.png) | 需要位图的场景 | 1024 × 1024 px，透明底 |
| [favicon.ico](favicon.ico) | 浏览器标签页、Windows 图标 | 16、24、32、48、64、128、256 px |
| [brand.css](brand.css) | 网页颜色变量 | 浅色与深色两套 |
| [preview.png](preview.png) | 设计预览 | 包含导航栏应用示意 |

以 SVG 为母版，字形均已转为路径。图形使用 100 × 100 画布，K 的笔画宽 15，端点与连接处为圆形。保持原始比例、星形位置和字标间距。常规排版时四周建议留出标志高度的四分之一。空间不足时切换为独立图标。

## 色彩与界面

| 元素 | 浅色背景 | 深色背景 |
| --- | --- | --- |
| K 与箭头渐变 | `#3288F4` → `#5043DC` | `#80CCFF` → `#9288FF` |
| Kili | `#182443` | `#FFFFFF` |
| down、选中导航与下划线 | `#3954D8` | `#91B5FF` |
| 四角星 | `#FF8399` | `#FF8399` |
| 标志背景示例 | `#FFFFFF` | `#11182F` |

浅色主按钮用靛蓝底白字，深色主按钮用浅蓝底深色字。导航选中态同时使用字重和下划线。粉色仅用于星形点缀。

## 网页接入示例

假设站点将本目录发布在 `/assets/brand/`，以下示例跟随系统主题。若页面自行切换主题，请按导航栏实际底色选择对应 SVG。

```html
<link rel="icon" href="/assets/brand/favicon.ico">
<link rel="stylesheet" href="/assets/brand/brand.css">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="/assets/brand/kilidown-dark.svg">
  <img src="/assets/brand/kilidown.svg" height="36" alt="Kilidown">
</picture>
```
