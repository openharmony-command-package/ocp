import AbilityConstant from '@ohos.app.ability.AbilityConstant';
import UIAbility from '@ohos.app.ability.UIAbility';
import Want from '@ohos.app.ability.Want';
import window from '@ohos.window';
import { configure, executeAction } from 'libocp_ui.so';

export default class EntryAbility extends UIAbility {
  onCreate(want: Want, _launchParam: AbilityConstant.LaunchParam): void {
    try {
      configure(this.context.filesDir);
    } catch (_err) {
      // Initialized or reported in page state
    }
    this.handleWant(want);
  }

  onNewWant(want: Want, _launchParam: AbilityConstant.LaunchParam): void {
    this.handleWant(want);
  }

  private handleWant(want: Want): void {
    const rawAction = want.parameters?.['ocp_action'];
    if (typeof rawAction === 'string' && rawAction.length > 0) {
      console.info(`[OCP] Executing want action: ${rawAction}`);
      executeAction(rawAction).then((raw: string) => {
        console.info(`[OCP] Want action completed: ${raw}`);
        AppStorage.setOrCreate('ocp_last_result', raw);
      }).catch((err: Error) => {
        console.error(`[OCP] Want action failed: ${err.message ?? err}`);
      });
    }
  }

  onWindowStageCreate(windowStage: window.WindowStage): void {
    try {
      configure(this.context.filesDir);
    } catch (_err) {
      // Initialized or reported in page state
    }
    windowStage.loadContent('pages/Index', (err) => {
      if (err && err.code) {
        console.error(`[OCP] Failed to load page: ${err.message ?? err.code}`);
      }
    });
  }
}
