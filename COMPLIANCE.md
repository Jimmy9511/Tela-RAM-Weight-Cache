# Compliance and redistribution notes

**This is an engineering/compliance discussion, not legal advice. Verify the
current vendor terms yourself before redistributing anything.**

## OSFMount (PassMark) — not included

Official references:

- Product/download page: <https://www.osforensics.com/tools/mount-disk-images.html>
- OSFMount User Guide (contains the PassMark EULA in Part IV):
  <https://www.osforensics.com/tools/OSFMount-Users-Guide.pdf>

The OSFMount 3.3.1000 installation on the test machine contains a vendor
`Readme.txt` with:

- `Copyright (C) 2010-2026 PassMark Software` and `All Rights Reserved`;
- a separate MIT-style permission paragraph for portions derived from the
  ImDisk Virtual Disk Driver (with Olof Lagerkvist's copyright);
- a reference to the full EULA in the user guide.

The MIT paragraph applies to portions of the software with that notice. It
should not be read as a blanket permission to redistribute the complete
PassMark OSFMount package. The installed materials do not contain an explicit
grant to repackage the PassMark installer, executables, driver, or help. The
maintainer has not asked PassMark for redistribution permission.

**Decision for this release:** no OSFMount files are shipped. The helper
checks for a user-installed OSFMount and errors if it is missing. The user
downloads and installs OSFMount from PassMark and accepts PassMark's EULA.

If you want to bundle OSFMount:

1. Obtain written permission from PassMark for the exact version and exact
   files you intend to redistribute.
2. Include the vendor's exact licence and notices, with any attribution
   required by the permission.
3. Do not describe the product as open source or rely on the ImDisk MIT
   paragraph for the entire package.

Do not add `osfmount.exe`, `OSFMount.com`, `OSFMount.exe`, `osfmount.sys`,
`win10/`, or vendor documentation to this repository or its release assets
unless that permission is documented.

## Tela-H3-Studio — source-available licence

<https://github.com/panxxpan/Tela-H3-Studio>

Tela-H3-Studio is distributed under the **Source-Available Community License,
Version 1.0**, included here as [LICENSE](LICENSE). It grants free use,
modification and distribution only to individuals for personal/hobbyist use,
accredited non-profit/academic users for non-commercial research/education, or
legal entities below the stated revenue/funding threshold. Redistribution
conditions include keeping the licence and copyright, marking modifications,
and keeping downstream users subject to the same terms, including the
commercial-use threshold.

This RAM add-on modifies and extends Tela-H3-Studio, so its integration files
and patch are distributed under the same licence. The upstream copyright is
retained. The modified files and insertion points are identified by the
`[ram-weights patch]` markers and by the installer/patch assets in this
repository. This project is not a fork and is not endorsed by the upstream
author.

## tela — Business Source License 1.1

<https://github.com/sfumato-ai/tela>

tela is distributed under the **Business Source License 1.1**. This repository
contains no tela binaries or tela source. Users must obtain an official tela
installation and comply with tela's own licence. The add-on invokes the
installed official `tela render` CLI; it does not grant any rights to tela.

## Model weights and generated media

No model weights, LoRAs, VAE files, tokenizer files, images, or videos are
included in this release. Model names in the docs/evidence identify the test
configuration only. Model weights and generated outputs have their own
licences and terms, which are the user's responsibility.

## AI-assisted implementation

Core code, tests and the initial release documentation were generated with
DeepSeek Harness (`deepseek-flash`), an AI coding agent, under the maintainer's
direction and on the maintainer's test machine. The human maintainer is
responsible for review, licensing, support and future changes. The repository
keeps the upstream licence and marks the add-on's changes. No warranty is
given; see the licence.

## 中文摘要

- **不分发 OSFMount**：PassMark 的 OSFMount 是免费软件，但本机安装材料只给出
  “All Rights Reserved”、面向 ImDisk 衍生部分的 MIT 声明以及 PassMark EULA，
  没有找到允许重新打包整个 OSFMount 产品的明确授权。因此本仓库/发布附件不含
  OSFMount 安装器、可执行文件、驱动或帮助文件；助手安装脚本只查找用户本机已装
  的 OSFMount。若要捆绑，先取得 PassMark 针对具体版本和文件的书面许可。
- **Tela-H3-Studio**：Source-Available Community License v1.0；本插件沿用该
  许可证、保留版权并标注修改，继续受其商业使用门槛约束。
- **tela**：Business Source License 1.1；本仓库不含 tela 二进制或源码，用户
  自分发/安装并遵守其条款。
- **模型权重与生成媒体**：不包含；测试中出现的模型名只说明配置。
- **代码来源**：DeepSeek Harness / deepseek-flash 在人类维护者指导下生成并在
  本机验证；维护者负责审查、许可与支持。
- 以上是工程合规讨论，不是法律意见；请自行复核最新条款。
