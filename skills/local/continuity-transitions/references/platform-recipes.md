# 各平台官方实现方案

本参考文档在 Stage 3 按项目实际技术栈按需读取对应小节。优先采用各平台官方共享元素与可打断动画接口，**禁止用 `setInterval` / 手写定时器手动算坐标**，也**禁止未经确认新增第三方动画库**。

---

## 1. Web 端

- **优先方案（检查目标浏览器/内核版本）**：使用 **View Transitions API**，为共享元素配置唯一 `view-transition-name`，覆盖同文档（SPA）与跨文档（MPA）切换；不支持的环境平滑降级为直接更新。
- **布局变更与局部重排**：使用 **FLIP** 机制（First 测初态 → Last 执行变更测末态 → Invert 计算反向 `transform` → Play 归零过渡）。
- **已有框架复用**（仅当项目已引入时直接使用，不额外安装）：
  - React / Motion：`layout` 与 `layoutId`
  - Svelte：`flip` 与 `crossfade`
  - Vue：`TransitionGroup`
- **路由切换**：统一从路由导航钩子触发过渡，不改写现有路由架构。

---

## 2. iOS 端（SwiftUI / UIKit）

实现前先核对项目最低部署版本（`IPHONEOS_DEPLOYMENT_TARGET`），低版本系统需做好 `#available` 分流与降级。

- **SwiftUI**：
  - 同视图树内的共享元素形变：使用 `matchedGeometryEffect(id:in:)`。
  - iOS 18+ Push 与 Sheet 卡片/缩略图展开：使用 `.navigationTransition(.zoom(sourceID:in:))` 配合 `.matchedTransitionSource(id:in:)`。
- **UIKit**：
  - iOS 18+ 原生缩放转场：在目标控制器设置 `preferredTransition = .zoom { context in sourceView }`（需配合 `#available(iOS 18.0, *)` 守卫）。
  - iOS 18 以下，或需要手势实时打断与精确控制路径的自定义转场：使用 `UIViewControllerAnimatedTransitioning` + `UIViewControllerInteractiveTransitioning` 配合 **`UIViewPropertyAnimator`**（利用 `interruptibleAnimator(using:)` 与 `fractionComplete` 支持中途反向接管和手势速度继承）。
- **约束提醒**：遵循项目既有路由边界（如 Router 协议封装转场代理），不在 ViewModel 或业务层直接耦合转场动画细节；遵守 Safe Area 边界与 `UIAccessibility.isReduceMotionEnabled`。

---

## 3. Android 端（Jetpack Compose / View）

- **Jetpack Compose**：
  - 共享元素与容器形变：使用 `SharedTransitionLayout` 配合 `Modifier.sharedElement` 与 `Modifier.sharedBounds`。
  - 状态切换与列表重排：使用 `AnimatedContent`、Lazy 列表项 `Modifier.animateItem`。
  - 手势返回：接入系统 **Predictive Back**。
- **View 体系**：
  - 容器展开与共享元素：使用 `MaterialContainerTransform` 与 Activity/Fragment 共享元素转场。

---

## 4. Flutter

- **跨路由共享元素**：使用 `Hero`。
- **卡片展开为详情页**：若项目已引入 `animations` 包，使用 `OpenContainer`；否则在既有路由动画框架内基于 `RectTween` 与可打断 `AnimationController` 实现。
- **列表/布局重排**：使用 `AnimatedList`、`AnimatedSwitcher` 与隐式动画组件。

---

## 5. 桌面端应用（Electron / Tauri / 原生）

- **Electron & Tauri**：
  - 采用 Web 端方案（View Transitions API + FLIP）。
  - **Tauri 必检**：在不同平台的系统 WebView（macOS WKWebView / Windows WebView2 / Linux WebKitGTK）实测 View Transitions 兼容性，必须保留无闪烁降级分支。
- **原生桌面应用（macOS AppKit/SwiftUI、Windows WinUI 等）**：
  - 按相同的起终点矩形测量、单元素插值、速度继承与可打断规则，调用各自平台的原生动画接口；遵守桌面端幅度更小、时长为手机端 2/3、不缩放整窗与 Resize 豁免原则。
