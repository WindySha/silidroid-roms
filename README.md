# silidroid-roms

[Silidroid](https://github.com/WindySha/Silidroid)（Apple Silicon Mac 上的 Android 模拟器）各 Android 版本的系统镜像。
`sdroid create NAME --android 11` 之类的命令第一次用到某个版本时，从这里的 Release 下载对应镜像，校验 SHA-256 后启动；
默认版本 Android 16 随 Silidroid 一起发布，不用下载。

| Android | API | 来源 | 文件 |
|---|---|---|---|
| 8.1 | 27 | redroid `8.1.0-latest` | `android-8.1-r1-system.erofs` |
| 9 | 28 | redroid `9.0.0-latest` | `android-9-r1-system.erofs` |
| 10 | 29 | redroid `10.0.0-latest` | `android-10-r1-system.erofs` |
| 11 | 30 | redroid `11.0.0-latest` | `android-11-r1-system.erofs` |
| 12 | 31 | redroid `12.0.0_64only-latest` | `android-12-r1-system.erofs` |
| 13 | 33 | redroid `13.0.0_64only-latest` | `android-13-r1-system.erofs` |
| 14 | 34 | redroid `14.0.0_64only-latest` | `android-14-r1-system.erofs` |
| 15 | 35 | redroid `15.0.0_64only-latest` | `android-15-r1-system.erofs` |
| 16 | 36 | redroid `16.0.0_64only-latest` | `android-16-r1-system.erofs` |
| 17 | 37 | AOSP Cuttlefish `aosp_cf_arm64_only_phone-userdebug` 16644040（CP2A.260605.016） | `android-17-r1-cuttlefish.zip` |

每个版本一个 Release，tag 就是表里的 id（如 `android-11-r1`），附件旁边有 `.sha256`。精确来源（Docker 镜像的
manifest digest、AOSP 构建号）见 [`roms.json`](roms.json)。

## 怎么来的

- **redroid**（8.1–16）：[redroid](https://github.com/remote-android/redroid-doc) 发布在 Docker Hub 的 arm64 镜像，
  按 digest 固定，用 `scripts/oci-pull.py` 拉取并展开各层（不需要 Docker），再用 `mkfs.erofs --tar=f` 原样写成
  erofs 镜像：文件内容、属主、权限和 file capabilities 都不改。Silidroid 对各版本的适配（显示、输入、64 位等）
  在它自己的 vendor 层和 init 里做，不改这里的镜像。
- **Android 17**：redroid 还没有 Android 17，这里用 AOSP 自己在 ci.android.com 上构建的 Cuttlefish 镜像，原样转存。

构建都在 GitHub Actions 上完成（`.github/workflows/build.yml`，`scripts/build-rom.py`）：`roms.json` 里还没有
Release 的条目会被构建并发布。Release 发布后不再覆盖；重新构建用新的 id（`-r2`……）。

## 许可

镜像里的软件保持其来源的许可（AOSP 的 Apache 2.0 等、redroid 及其使用的组件），这里只是原样转存和格式转换；
这些镜像不含 Google 移动服务（GMS）。脚本以 Apache 2.0 发布。
