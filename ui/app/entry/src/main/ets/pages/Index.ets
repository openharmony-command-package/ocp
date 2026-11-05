import { executeAction, getSnapshot, validateServiceUrl } from 'libocp_ui.so';

interface PublisherInfo {
  name: string;
  url: string;
}

interface ProvenanceInfo {
  repository: string;
  upstream: string;
  publisher: PublisherInfo;
}

interface PackageItem {
  name: string;
  versions: string[];
  latest: string;
  installed: string | null;
  commands: string[];
  provenance: ProvenanceInfo;
}

interface TapItem {
  name: string;
  url: string;
}

interface SnapshotData {
  repository: string;
  taps: TapItem[];
  packages: PackageItem[];
}

interface ActionResult {
  label: string;
  success: boolean;
  output: string;
  snapshot: SnapshotData;
}

function emptySnapshot(): SnapshotData {
  return {
    repository: '',
    taps: [],
    packages: [],
  };
}

function toolShortName(fullName: string): string {
  const idx = fullName.indexOf('/');
  return idx >= 0 ? fullName.substring(idx + 1) : fullName;
}

function tapShortName(fullName: string): string {
  const idx = fullName.indexOf('/');
  return idx >= 0 ? fullName.substring(0, idx) : '';
}

function upstreamProject(url: string): string {
  const prefix = 'https://github.com/';
  if (url.startsWith(prefix)) {
    const rest = url.substring(prefix.length).replace(/\/+$/, '');
    const parts = rest.split('/');
    if (parts.length >= 2 && parts[0].length > 0 && parts[1].length > 0) {
      return `${parts[0]}/${parts[1]}`;
    }
  }
  return url;
}

@Entry
@Component
struct Index {
  @State page: string = 'Tools';
  @State navigation: string = 'Tools';
  @State generation: number = 0;
  @State snapshot: SnapshotData = emptySnapshot();
  @State selectedPkg: string = '';
  @State selectedVersion: string = '';
  @State versionMenuOpen: boolean = false;
  @State selectedCommand: string = '';
  @State commandMenuOpen: boolean = false;
  @State busy: boolean = false;
  @State status: string = '准备就绪';
  @State failed: boolean = false;
  @State logs: string = '';
  @State confirmUninstall: boolean = false;
  @State query: string = '';
  @State tapNameInput: string = '';
  @State tapUrlInput: string = '';
  @State darkMode: boolean = false;
  @StorageProp('ocp_last_result') @Watch('onExternalResult') externalResult: string = '';
  private debugClickCount: number = 0;
  private debugLastClickMs: number = 0;

  onExternalResult(): void {
    if (!this.externalResult || this.externalResult.length === 0) {
      return;
    }
    try {
      const res = JSON.parse(this.externalResult) as ActionResult;
      this.snapshot = res.snapshot;
      this.syncSelectedCommand(res.snapshot);
      this.failed = !res.success;
      this.status = `${res.label}：${res.success ? '成功' : '失败'}`;
      this.logs = res.output;
      this.busy = false;
    } catch (_e) {
      // Ignore malformed external state
    }
  }

  aboutToAppear(): void {
    try {
      const raw = getSnapshot();
      const parsed = JSON.parse(raw) as SnapshotData;
      this.snapshot = parsed;
      this.syncSelectedCommand(parsed);
      if (parsed.taps && parsed.taps.length > 0) {
        this.runAction('{"type":"refresh"}', '刷新工具与安装状态');
      }
    } catch (e) {
      this.failed = true;
      this.status = '初始化失败';
      this.logs = `${e}`;
    }
  }

  onBackPress(): boolean {
    if (this.confirmUninstall) {
      this.confirmUninstall = false;
      return true;
    }
    if (this.page === 'Tools') {
      return false;
    }
    this.navigateBack();
    return true;
  }

  private syncSelectedCommand(snap: SnapshotData): void {
    const cmds = this.installedCommandsFrom(snap);
    if (cmds.length > 0 && cmds.indexOf(this.selectedCommand) < 0) {
      this.selectedCommand = cmds[0];
    } else if (cmds.length === 0) {
      this.selectedCommand = '';
    }
  }

  private installedCommandsFrom(snap: SnapshotData): string[] {
    const out: string[] = [];
    for (let i = 0; i < snap.packages.length; i++) {
      const pkg = snap.packages[i];
      if (pkg.installed !== null && pkg.installed !== undefined) {
        for (let j = 0; j < pkg.commands.length; j++) {
          const cmd = pkg.commands[j];
          if (out.indexOf(cmd) < 0) {
            out.push(cmd);
          }
        }
      }
    }
    out.sort();
    return out;
  }

  private bgColor(): string {
    return this.darkMode ? '#09090B' : '#FFFFFF';
  }

  private cardBgColor(): string {
    return this.darkMode ? '#18181B' : '#FFFFFF';
  }

  private strokeColor(): string {
    return this.darkMode ? '#27272A' : '#E4E4E7';
  }

  private fgColor(): string {
    return this.darkMode ? '#FAFAFA' : '#09090B';
  }

  private mutedColor(): string {
    return this.darkMode ? '#A1A1AA' : '#71717A';
  }

  private navSelectedBg(): string {
    return this.darkMode ? '#27272A' : '#F4F4F5';
  }

  private navigateTo(target: string): void {
    this.generation += 1;
    this.failed = false;
    this.logs = '';
    if (!this.busy) {
      this.status = '准备就绪';
    }
    this.page = target;
    if (target !== 'Details' && target !== 'Debug') {
      this.navigation = target;
    }
    this.confirmUninstall = false;
    this.versionMenuOpen = false;
    this.commandMenuOpen = false;
  }

  private navigateBack(): void {
    if (this.page === 'Details' || this.page === 'Debug') {
      this.navigateTo(this.navigation);
    } else {
      this.navigateTo('Tools');
    }
  }

  private backLabel(): string {
    return this.navigation === 'Installed' ? '← 已安装' : '← 工具';
  }

  private openPackage(pkg: PackageItem): void {
    this.selectedPkg = pkg.name;
    if (pkg.latest && pkg.latest.length > 0) {
      this.selectedVersion = pkg.latest;
    } else if (pkg.versions.length > 0) {
      this.selectedVersion = pkg.versions[pkg.versions.length - 1];
    } else {
      this.selectedVersion = '';
    }
    this.navigateTo('Details');
  }

  private findSelectedPackage(): PackageItem | null {
    for (let i = 0; i < this.snapshot.packages.length; i++) {
      if (this.snapshot.packages[i].name === this.selectedPkg) {
        return this.snapshot.packages[i];
      }
    }
    return null;
  }

  private filteredPackages(installedOnly: boolean): PackageItem[] {
    const needle = this.query.trim().toLowerCase();
    const out: PackageItem[] = [];
    for (let i = 0; i < this.snapshot.packages.length; i++) {
      const pkg = this.snapshot.packages[i];
      if (installedOnly && (pkg.installed === null || pkg.installed === undefined)) {
        continue;
      }
      if (needle.length > 0) {
        const hay = `${pkg.name} ${pkg.provenance.publisher.name} ${upstreamProject(pkg.provenance.upstream)} ${pkg.commands.join(' ')}`.toLowerCase();
        if (hay.indexOf(needle) < 0) {
          continue;
        }
      }
      out.push(pkg);
    }
    return out;
  }

  private runAction(actionJson: string, label: string): void {
    if (this.busy) {
      return;
    }
    this.busy = true;
    this.confirmUninstall = false;
    this.failed = false;
    this.status = `正在${label}…`;
    this.logs = '';
    const gen = this.generation;
    executeAction(actionJson).then((raw: string) => {
      console.info(`[OCP] UI action completed: ${raw}`);
      const res = JSON.parse(raw) as ActionResult;
      this.snapshot = res.snapshot;
      this.syncSelectedCommand(res.snapshot);
      if (gen === this.generation) {
        this.failed = !res.success;
        this.status = `${res.label}：${res.success ? '成功' : '失败'}`;
        this.logs = res.output;
      } else {
        this.status = '准备就绪';
      }
      this.busy = false;
    }).catch((err: Error) => {
      if (gen === this.generation) {
        this.failed = true;
        this.status = `${label}失败`;
        this.logs = `${err.message ?? err}`;
      } else {
        this.status = '准备就绪';
      }
      this.busy = false;
    });
  }

  private handleVersionClick(): void {
    const now = Date.now();
    if (now - this.debugLastClickMs > 2000) {
      this.debugClickCount = 0;
    }
    this.debugLastClickMs = now;
    this.debugClickCount += 1;
    if (this.debugClickCount >= 7) {
      this.debugClickCount = 0;
      this.syncSelectedCommand(this.snapshot);
      this.navigateTo('Debug');
    }
  }

  @Builder
  NavButton(target: string, label: string) {
    Button(label, { type: ButtonType.Normal })
      .width('100%')
      .height(40)
      .borderRadius(6)
      .fontSize(14)
      .fontWeight(this.navigation === target ? FontWeight.Medium : FontWeight.Regular)
      .fontColor(this.fgColor())
      .backgroundColor(this.navigation === target ? this.navSelectedBg() : Color.Transparent)
      .margin({ bottom: 4 })
      .onClick(() => {
        this.navigateTo(target);
      })
  }

  @Builder
  ToolbarView() {
    Row() {
      if (this.page === 'Tools' || this.page === 'Installed') {
        TextInput({ text: this.query, placeholder: '搜索工具、仓库或发布者…' })
          .layoutWeight(1)
          .height(40)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor(), radius: 6 })
          .onChange((val: string) => {
            this.query = val;
          })
        Button('刷新', { type: ButtonType.Normal })
          .height(40)
          .padding({ left: 16, right: 16 })
          .margin({ left: 12 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor() })
          .enabled(!this.busy)
          .onClick(() => {
            this.runAction('{"type":"refresh"}', '刷新工具与安装状态');
          })
      } else if (this.page === 'Details') {
        Button(this.backLabel(), { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 12, right: 12 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(Color.Transparent)
          .onClick(() => {
            this.navigateBack();
          })
        Blank().layoutWeight(1)
        if (this.findSelectedPackage() !== null) {
          Button('安装所选版本', { type: ButtonType.Normal })
            .height(36)
            .padding({ left: 14, right: 14 })
            .borderRadius(6)
            .fontSize(14)
            .fontColor('#FFFFFF')
            .backgroundColor('#18181B')
            .enabled(!this.busy && this.selectedVersion.length > 0)
            .onClick(() => {
              const payload = JSON.stringify({
                type: 'install',
                name: this.selectedPkg,
                version: this.selectedVersion,
              });
              this.runAction(payload, `安装 ${this.selectedPkg} ${this.selectedVersion}`);
            })
          if (this.findSelectedPackage()?.installed !== null &&
              this.findSelectedPackage()?.installed !== undefined &&
              this.findSelectedPackage()?.latest !== '' &&
              this.findSelectedPackage()?.installed !== this.findSelectedPackage()?.latest) {
            Button('更新到最新版本', { type: ButtonType.Normal })
              .height(36)
              .padding({ left: 14, right: 14 })
              .margin({ left: 8 })
              .borderRadius(6)
              .fontSize(14)
              .fontColor(this.fgColor())
              .backgroundColor(this.cardBgColor())
              .border({ width: 1, color: this.strokeColor() })
              .enabled(!this.busy)
              .onClick(() => {
                const payload = JSON.stringify({
                  type: 'upgrade',
                  name: this.selectedPkg,
                });
                this.runAction(payload, `更新 ${this.selectedPkg}`);
              })
          }
          if (this.findSelectedPackage()?.installed !== null &&
              this.findSelectedPackage()?.installed !== undefined) {
            Button('卸载', { type: ButtonType.Normal })
              .height(36)
              .padding({ left: 14, right: 14 })
              .margin({ left: 8 })
              .borderRadius(6)
              .fontSize(14)
              .fontColor('#FFFFFF')
              .backgroundColor('#DC2626')
              .enabled(!this.busy)
              .onClick(() => {
                this.confirmUninstall = true;
              })
          }
        }
      } else if (this.page === 'Debug') {
        Button('← 关于', { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 12, right: 12 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(Color.Transparent)
          .onClick(() => {
            this.navigateBack();
          })
        Blank().layoutWeight(1)
        Button('环境诊断', { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 14, right: 14 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor() })
          .enabled(!this.busy)
          .onClick(() => {
            this.runAction('{"type":"doctor"}', '运行 OCP 环境诊断');
          })
        Button('Zig 命令测试', { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 14, right: 14 })
          .margin({ left: 8 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor() })
          .enabled(!this.busy)
          .onClick(() => {
            this.runAction('{"type":"test_zig"}', 'Zig 命令测试');
          })
        Button('Zig 编译测试', { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 14, right: 14 })
          .margin({ left: 8 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor('#FFFFFF')
          .backgroundColor('#18181B')
          .enabled(!this.busy)
          .onClick(() => {
            this.runAction('{"type":"test_compile"}', 'Zig 编译测试');
          })
      }
    }
    .width('100%')
    .alignItems(VerticalAlign.Center)
  }

  @Builder
  FeedbackView() {
    if (this.status !== '准备就绪' || this.busy || this.failed) {
      Column() {
        if (this.failed) {
          Column() {
            Text(this.status)
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor('#DC2626')
            if (this.logs.length > 0) {
              Text(this.logs)
                .fontSize(13)
                .fontColor('#DC2626')
                .margin({ top: 4 })
            }
          }
          .width('100%')
          .alignItems(HorizontalAlign.Start)
          .padding(12)
          .borderRadius(6)
          .border({ width: 1, color: '#FCA5A5' })
          .backgroundColor(this.darkMode ? '#3F1D1D' : '#FEF2F2')
        } else {
          Row() {
            if (this.busy) {
              LoadingProgress()
                .width(18)
                .height(18)
                .margin({ right: 8 })
            }
            Text(this.status)
              .fontSize(14)
              .fontColor(this.mutedColor())
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)
        }
      }
      .width('100%')
      .margin({ bottom: 16 })
    }
  }

  @Builder
  ToolsView(installedOnly: boolean) {
    Column() {
      if (this.filteredPackages(installedOnly).length === 0) {
        Column() {
          Text(this.busy ? '正在加载仓库…' : '没有匹配的工具')
            .fontSize(16)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.fgColor())
          Text('在仓库页面注册来源，刷新后即可选择工具。')
            .fontSize(13)
            .fontColor(this.mutedColor())
            .margin({ top: 6 })
          Button('管理仓库', { type: ButtonType.Normal })
            .height(36)
            .padding({ left: 14, right: 14 })
            .margin({ top: 16 })
            .borderRadius(6)
            .fontSize(14)
            .fontColor(this.fgColor())
            .backgroundColor(this.cardBgColor())
            .border({ width: 1, color: this.strokeColor() })
            .onClick(() => {
              this.navigateTo('Repositories');
            })
        }
        .width('100%')
        .alignItems(HorizontalAlign.Start)
        .padding(16)
        .borderRadius(8)
        .border({ width: 1, color: this.strokeColor() })
        .backgroundColor(this.cardBgColor())
      } else {
        Column() {
          Row() {
            Text('工具').fontSize(13).fontColor(this.mutedColor()).layoutWeight(18).padding({ left: 12, right: 12 })
            Text('已安装').fontSize(13).fontColor(this.mutedColor()).layoutWeight(10).padding({ left: 12, right: 12 })
            Text('最新版本').fontSize(13).fontColor(this.mutedColor()).layoutWeight(10).padding({ left: 12, right: 12 })
            Text('来源仓库').fontSize(13).fontColor(this.mutedColor()).layoutWeight(12).padding({ left: 12, right: 12 })
            Text('包发布者').fontSize(13).fontColor(this.mutedColor()).layoutWeight(16).padding({ left: 12, right: 12 })
            Text('上游项目').fontSize(13).fontColor(this.mutedColor()).layoutWeight(24).padding({ left: 12, right: 12 })
            Text('操作').fontSize(13).fontColor(this.mutedColor()).layoutWeight(10).padding({ left: 12, right: 12 })
          }
          .width('100%')
          .height(40)
          .alignItems(VerticalAlign.Center)
          .border({ width: { bottom: 1 }, color: this.strokeColor() })

          ForEach(this.filteredPackages(installedOnly), (pkg: PackageItem) => {
            Row() {
              Column() {
                Text(toolShortName(pkg.name))
                  .fontSize(14)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(this.fgColor())
                Text(pkg.name)
                  .fontSize(12)
                  .fontColor(this.mutedColor())
                  .margin({ top: 2 })
              }
              .layoutWeight(18)
              .padding(12)
              .alignItems(HorizontalAlign.Start)

              Text(pkg.installed ? pkg.installed : '未安装')
                .fontSize(13)
                .fontColor(this.fgColor())
                .layoutWeight(10)
                .padding(12)

              Text(pkg.latest)
                .fontSize(13)
                .fontColor(this.fgColor())
                .layoutWeight(10)
                .padding(12)

              Text(tapShortName(pkg.name))
                .fontSize(12)
                .fontColor(this.fgColor())
                .layoutWeight(12)
                .padding(12)

              Text(pkg.provenance.publisher.name.length > 0 ? pkg.provenance.publisher.name : '未声明')
                .fontSize(13)
                .fontColor(this.fgColor())
                .layoutWeight(16)
                .padding(12)

              Text(upstreamProject(pkg.provenance.upstream).length > 0 ? upstreamProject(pkg.provenance.upstream) : '未声明')
                .fontSize(13)
                .fontColor(this.mutedColor())
                .layoutWeight(24)
                .padding(12)

              Column() {
                Button('管理', { type: ButtonType.Normal })
                  .height(32)
                  .padding({ left: 12, right: 12 })
                  .borderRadius(6)
                  .fontSize(13)
                  .fontColor(this.fgColor())
                  .backgroundColor(this.cardBgColor())
                  .border({ width: 1, color: this.strokeColor() })
                  .enabled(!this.busy)
                  .onClick(() => {
                    this.openPackage(pkg);
                  })
              }
              .layoutWeight(10)
              .padding(12)
              .alignItems(HorizontalAlign.Start)
            }
            .width('100%')
            .constraintSize({ minHeight: 64 })
            .alignItems(VerticalAlign.Center)
            .border({ width: { bottom: 1 }, color: this.strokeColor() })
          }, (pkg: PackageItem) => `${pkg.name}-${pkg.installed ?? 'none'}-${pkg.latest}`)
        }
        .width('100%')
        .borderRadius(8)
        .border({ width: 1, color: this.strokeColor() })
        .backgroundColor(this.cardBgColor())
      }
    }
    .width('100%')
  }

  @Builder
  DetailsView() {
    if (this.findSelectedPackage() === null) {
      Text('该工具不在活动索引中，请刷新仓库。')
        .fontSize(14)
        .fontColor(this.mutedColor())
    } else {
      Column() {
        Column() {
          Text(toolShortName(this.selectedPkg))
            .fontSize(18)
            .fontWeight(FontWeight.Bold)
            .fontColor(this.fgColor())
          Text(this.selectedPkg)
            .fontSize(13)
            .fontColor(this.mutedColor())
            .margin({ top: 4, bottom: 16 })

          Row() {
            Text('仓库').fontSize(13).fontColor(this.mutedColor()).layoutWeight(1)
            Text('已安装').fontSize(13).fontColor(this.mutedColor()).layoutWeight(1)
            Text('最新版本').fontSize(13).fontColor(this.mutedColor()).layoutWeight(1)
          }
          .width('100%')
          .padding({ top: 8, bottom: 8 })
          .border({ width: { bottom: 1 }, color: this.strokeColor() })

          Row() {
            Text(tapShortName(this.selectedPkg)).fontSize(14).fontColor(this.fgColor()).layoutWeight(1)
            Text(this.findSelectedPackage()?.installed ?? '未安装').fontSize(14).fontColor(this.fgColor()).layoutWeight(1)
            Text(this.findSelectedPackage()?.latest ?? '').fontSize(14).fontColor(this.fgColor()).layoutWeight(1)
          }
          .width('100%')
          .padding({ top: 10, bottom: 10 })
          .border({ width: { bottom: 1 }, color: this.strokeColor() })

          Column() {
            Row() {
              Text('包发布者').fontSize(13).fontColor(this.mutedColor()).width(120)
              Text(this.findSelectedPackage()?.provenance.publisher.name || '未声明')
                .fontSize(13).fontColor(this.fgColor()).layoutWeight(1)
            }.width('100%').padding({ top: 6, bottom: 6 })
            Row() {
              Text('发布者主页').fontSize(13).fontColor(this.mutedColor()).width(120)
              Text(this.findSelectedPackage()?.provenance.publisher.url ?? '')
                .fontSize(13).fontColor(this.fgColor()).layoutWeight(1)
            }.width('100%').padding({ top: 6, bottom: 6 })
            Row() {
              Text('仓库索引').fontSize(13).fontColor(this.mutedColor()).width(120)
              Text(this.findSelectedPackage()?.provenance.repository ?? '')
                .fontSize(13).fontColor(this.fgColor()).layoutWeight(1)
            }.width('100%').padding({ top: 6, bottom: 6 })
            Row() {
              Text('上游项目').fontSize(13).fontColor(this.mutedColor()).width(120)
              Text(this.findSelectedPackage()?.provenance.upstream ?? '')
                .fontSize(13).fontColor(this.fgColor()).layoutWeight(1)
            }.width('100%').padding({ top: 6, bottom: 6 })
            Row() {
              Text('可执行命令').fontSize(13).fontColor(this.mutedColor()).width(120)
              Text((this.findSelectedPackage()?.commands ?? []).join(', '))
                .fontSize(13).fontColor(this.fgColor()).layoutWeight(1)
            }.width('100%').padding({ top: 6, bottom: 6 })
          }
          .width('100%')
          .margin({ top: 16 })

          Text('安装版本')
            .fontSize(13)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.fgColor())
            .margin({ top: 20, bottom: 8 })

          Row() {
            Text(this.selectedVersion)
              .fontSize(14)
              .fontColor(this.fgColor())
            Blank().layoutWeight(1)
            Text('▼')
              .fontSize(12)
              .fontColor(this.mutedColor())
          }
          .width('100%')
          .height(40)
          .padding({ left: 12, right: 12 })
          .borderRadius(6)
          .border({ width: 1, color: this.strokeColor() })
          .backgroundColor(this.cardBgColor())
          .enabled(!this.busy)
          .onClick(() => {
            this.versionMenuOpen = !this.versionMenuOpen;
          })

          if (this.versionMenuOpen) {
            Column() {
              ForEach(this.findSelectedPackage()?.versions ?? [], (ver: string) => {
                Row() {
                  Text(ver)
                    .fontSize(14)
                    .fontColor(this.fgColor())
                }
                .width('100%')
                .height(36)
                .padding({ left: 12, right: 12 })
                .onClick(() => {
                  this.selectedVersion = ver;
                  this.versionMenuOpen = false;
                })
              }, (ver: string) => ver)
            }
            .width('100%')
            .margin({ top: 4 })
            .borderRadius(6)
            .border({ width: 1, color: this.strokeColor() })
            .backgroundColor(this.cardBgColor())
          }

          Text(`提供命令：${(this.findSelectedPackage()?.commands ?? []).join(', ')}`)
            .fontSize(13)
            .fontColor(this.mutedColor())
            .margin({ top: 10 })
        }
        .width('100%')
        .alignItems(HorizontalAlign.Start)
        .padding(16)
        .borderRadius(8)
        .border({ width: 1, color: this.strokeColor() })
        .backgroundColor(this.cardBgColor())

        if (this.confirmUninstall) {
          Column() {
            Text(`卸载 ${this.selectedPkg}？`)
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor(this.fgColor())
            Text('工具导出的命令将从设备中移除。')
              .fontSize(13)
              .fontColor(this.mutedColor())
              .margin({ top: 6, bottom: 16 })
            Row() {
              Button('取消', { type: ButtonType.Normal })
                .height(36)
                .layoutWeight(1)
                .borderRadius(6)
                .fontSize(14)
                .fontColor(this.fgColor())
                .backgroundColor(this.cardBgColor())
                .border({ width: 1, color: this.strokeColor() })
                .onClick(() => {
                  this.confirmUninstall = false;
                })
              Button('确认卸载', { type: ButtonType.Normal })
                .height(36)
                .layoutWeight(1)
                .margin({ left: 12 })
                .borderRadius(6)
                .fontSize(14)
                .fontColor('#FFFFFF')
                .backgroundColor('#DC2626')
                .onClick(() => {
                  const payload = JSON.stringify({
                    type: 'uninstall',
                    name: this.selectedPkg,
                  });
                  this.runAction(payload, `卸载 ${this.selectedPkg}`);
                })
            }
            .width('100%')
          }
          .width('100%')
          .alignItems(HorizontalAlign.Start)
          .padding(16)
          .margin({ top: 16 })
          .borderRadius(8)
          .border({ width: 1, color: this.strokeColor() })
          .backgroundColor(this.cardBgColor())
        }
      }
      .width('100%')
    }
  }

  @Builder
  RepositoriesView() {
    Column() {
      ForEach(this.snapshot.taps, (tap: TapItem) => {
        Column() {
          Text(tap.name)
            .fontSize(16)
            .fontWeight(FontWeight.Bold)
            .fontColor(this.fgColor())
          Text(tap.url)
            .fontSize(13)
            .fontColor(this.mutedColor())
            .margin({ top: 4, bottom: 12 })
          Button('移除仓库', { type: ButtonType.Normal })
            .height(36)
            .padding({ left: 14, right: 14 })
            .borderRadius(6)
            .fontSize(14)
            .fontColor(this.fgColor())
            .backgroundColor(this.cardBgColor())
            .border({ width: 1, color: this.strokeColor() })
            .enabled(!this.busy)
            .onClick(() => {
              const payload = JSON.stringify({
                type: 'tap_remove',
                name: tap.name,
              });
              this.runAction(payload, `移除仓库 ${tap.name}`);
            })
        }
        .width('100%')
        .alignItems(HorizontalAlign.Start)
        .padding(16)
        .margin({ bottom: 16 })
        .borderRadius(8)
        .border({ width: 1, color: this.strokeColor() })
        .backgroundColor(this.cardBgColor())
      }, (tap: TapItem) => `${tap.name}-${tap.url}`)

      Column() {
        Text('添加仓库')
          .fontSize(16)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.fgColor())
        Text('使用维护者提供的仓库名称与索引地址。')
          .fontSize(13)
          .fontColor(this.mutedColor())
          .margin({ top: 4, bottom: 16 })

        Text('仓库名称')
          .fontSize(13)
          .fontColor(this.fgColor())
          .margin({ bottom: 6 })
        TextInput({ text: this.tapNameInput, placeholder: 'community' })
          .width('100%')
          .height(40)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor(), radius: 6 })
          .enabled(!this.busy)
          .onChange((val: string) => {
            this.tapNameInput = val;
          })

        Text('索引地址')
          .fontSize(13)
          .fontColor(this.fgColor())
          .margin({ top: 14, bottom: 6 })
        TextInput({ text: this.tapUrlInput, placeholder: 'https://…/index.tar.gz' })
          .width('100%')
          .height(40)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor(), radius: 6 })
          .enabled(!this.busy)
          .onChange((val: string) => {
            this.tapUrlInput = val;
          })

        Button('添加并更新', { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 16, right: 16 })
          .margin({ top: 16 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor('#FFFFFF')
          .backgroundColor('#18181B')
          .enabled(!this.busy && this.tapNameInput.trim().length > 0 && this.tapUrlInput.trim().length > 0)
          .onClick(() => {
            const err = validateServiceUrl(this.tapUrlInput.trim());
            if (err.length > 0) {
              this.failed = true;
              this.status = '注册仓库失败';
              this.logs = err;
              return;
            }
            const name = this.tapNameInput.trim();
            const url = this.tapUrlInput.trim();
            const payload = JSON.stringify({
              type: 'tap_add',
              name: name,
              url: url,
            });
            this.runAction(payload, `注册仓库 ${name}`);
          })
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .padding(16)
      .borderRadius(8)
      .border({ width: 1, color: this.strokeColor() })
      .backgroundColor(this.cardBgColor())
    }
    .width('100%')
  }

  @Builder
  SettingsView() {
    Column() {
      Text('外观')
        .fontSize(16)
        .fontWeight(FontWeight.Bold)
        .fontColor(this.fgColor())
      Text('使用原生 ArkTS 界面与明暗主题切换。')
        .fontSize(13)
        .fontColor(this.mutedColor())
        .margin({ top: 4, bottom: 16 })
      Button('切换明暗主题', { type: ButtonType.Normal })
        .height(36)
        .padding({ left: 14, right: 14 })
        .borderRadius(6)
        .fontSize(14)
        .fontColor(this.fgColor())
        .backgroundColor(this.cardBgColor())
        .border({ width: 1, color: this.strokeColor() })
        .onClick(() => {
          this.darkMode = !this.darkMode;
        })
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
    .padding(16)
    .borderRadius(8)
    .border({ width: 1, color: this.strokeColor() })
    .backgroundColor(this.cardBgColor())
  }

  @Builder
  AboutView() {
    Column() {
      Text('OCP')
        .fontSize(18)
        .fontWeight(FontWeight.Bold)
        .fontColor(this.fgColor())
      Text('OpenHarmony Command Package')
        .fontSize(13)
        .fontColor(this.mutedColor())
        .margin({ top: 4, bottom: 16 })
      Image($r('app.media.ocp'))
        .width(64)
        .height(64)
        .margin({ bottom: 12 })
      Text('安装、更新与管理 OpenHarmony 命令工具。')
        .fontSize(14)
        .fontColor(this.fgColor())
      Button('版本 0.5.0', { type: ButtonType.Normal })
        .height(36)
        .padding({ left: 12, right: 12 })
        .margin({ top: 12, bottom: 8 })
        .borderRadius(6)
        .fontSize(14)
        .fontColor(this.fgColor())
        .backgroundColor(Color.Transparent)
        .onClick(() => {
          this.handleVersionClick();
        })
      Text('ArkTS · OpenHarmony · com.richerfu.ocp')
        .fontSize(13)
        .fontColor(this.mutedColor())
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
    .padding(16)
    .borderRadius(8)
    .border({ width: 1, color: this.strokeColor() })
    .backgroundColor(this.cardBgColor())
  }

  @Builder
  DebugView() {
    Column() {
      Column() {
        Text('已安装命令')
          .fontSize(16)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.fgColor())
        Text('选择已安装工具提供的命令，执行 --version。')
          .fontSize(13)
          .fontColor(this.mutedColor())
          .margin({ top: 4, bottom: 12 })

        Row() {
          Text(this.selectedCommand.length > 0 ? this.selectedCommand : '无已安装命令')
            .fontSize(14)
            .fontColor(this.fgColor())
          Blank().layoutWeight(1)
          Text('▼')
            .fontSize(12)
            .fontColor(this.mutedColor())
        }
        .width('100%')
        .height(40)
        .padding({ left: 12, right: 12 })
        .borderRadius(6)
        .border({ width: 1, color: this.strokeColor() })
        .backgroundColor(this.cardBgColor())
        .enabled(!this.busy)
        .onClick(() => {
          this.commandMenuOpen = !this.commandMenuOpen;
        })

        if (this.commandMenuOpen) {
          Column() {
            ForEach(this.installedCommandsFrom(this.snapshot), (cmd: string) => {
              Row() {
                Text(cmd)
                  .fontSize(14)
                  .fontColor(this.fgColor())
              }
              .width('100%')
              .height(36)
              .padding({ left: 12, right: 12 })
              .onClick(() => {
                this.selectedCommand = cmd;
                this.commandMenuOpen = false;
              })
            }, (cmd: string) => cmd)
          }
          .width('100%')
          .margin({ top: 4 })
          .borderRadius(6)
          .border({ width: 1, color: this.strokeColor() })
          .backgroundColor(this.cardBgColor())
        }

        Button('运行命令测试', { type: ButtonType.Normal })
          .height(36)
          .padding({ left: 14, right: 14 })
          .margin({ top: 16 })
          .borderRadius(6)
          .fontSize(14)
          .fontColor(this.fgColor())
          .backgroundColor(this.cardBgColor())
          .border({ width: 1, color: this.strokeColor() })
          .enabled(!this.busy && this.selectedCommand.length > 0)
          .onClick(() => {
            const payload = JSON.stringify({
              type: 'run_version',
              command: this.selectedCommand,
            });
            this.runAction(payload, `运行 ${this.selectedCommand} --version`);
          })
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .padding(16)
      .borderRadius(8)
      .border({ width: 1, color: this.strokeColor() })
      .backgroundColor(this.cardBgColor())

      Column() {
        Text('测试输出')
          .fontSize(16)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.fgColor())
        Text('原生命令与诊断输出。')
          .fontSize(13)
          .fontColor(this.mutedColor())
          .margin({ top: 4, bottom: 12 })
        Text(this.logs)
          .fontSize(13)
          .fontColor(this.fgColor())
          .width('100%')
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .padding(16)
      .margin({ top: 16 })
      .borderRadius(8)
      .border({ width: 1, color: this.strokeColor() })
      .backgroundColor(this.cardBgColor())
    }
    .width('100%')
  }

  build() {
    Row() {
      // Sidebar Navigation
      Column() {
        Row() {
          Image($r('app.media.ocp'))
            .width(32)
            .height(32)
          Column() {
            Text('OCP')
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor(this.fgColor())
            Text('Command Package')
              .fontSize(12)
              .fontColor(this.mutedColor())
          }
          .margin({ left: 10 })
          .alignItems(HorizontalAlign.Start)
        }
        .height(52)
        .alignItems(VerticalAlign.Center)
        .margin({ bottom: 20 })

        this.NavButton('Tools', '工具')
        this.NavButton('Installed', '已安装')
        this.NavButton('Repositories', '仓库')
        this.NavButton('Settings', '设置')
        this.NavButton('About', '关于')

        Blank().layoutWeight(1)
        Text('OpenHarmony')
          .fontSize(12)
          .fontColor(this.mutedColor())
      }
      .width(196)
      .height('100%')
      .padding(16)
      .alignItems(HorizontalAlign.Start)
      .backgroundColor(this.bgColor())
      .border({ width: { right: 1 }, color: this.strokeColor() })

      // Main Content Area
      Column() {
        if (this.page === 'Tools' || this.page === 'Installed' || this.page === 'Details' || this.page === 'Debug') {
          Column() {
            this.ToolbarView()
          }
          .width('100%')
          .padding({ left: 24, right: 24, top: 20, bottom: 12 })
        }

        Scroll() {
          Column() {
            this.FeedbackView()
            if (this.page === 'Tools') {
              this.ToolsView(false)
            } else if (this.page === 'Installed') {
              this.ToolsView(true)
            } else if (this.page === 'Repositories') {
              this.RepositoriesView()
            } else if (this.page === 'Details') {
              this.DetailsView()
            } else if (this.page === 'Settings') {
              this.SettingsView()
            } else if (this.page === 'About') {
              this.AboutView()
            } else if (this.page === 'Debug') {
              this.DebugView()
            }
          }
          .width('100%')
          .alignItems(HorizontalAlign.Start)
          .padding({ left: 24, right: 24, top: 12, bottom: 24 })
        }
        .width('100%')
        .layoutWeight(1)
        .align(Alignment.TopStart)
      }
      .layoutWeight(1)
      .height('100%')
      .backgroundColor(this.bgColor())
    }
    .width('100%')
    .height('100%')
    .backgroundColor(this.bgColor())
  }
}
