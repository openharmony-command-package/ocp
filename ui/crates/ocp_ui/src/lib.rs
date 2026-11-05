use napi_derive_ohos::napi;
use napi_ohos::bindgen_prelude::AsyncTask;
use napi_ohos::{Env, Error, Result, Task};
use ocp_client::{Action, PackageClient, ServiceUrl, Snapshot};
use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::sync::{Arc, OnceLock};

static CLIENT: OnceLock<Arc<PackageClient>> = OnceLock::new();
static FILES: OnceLock<PathBuf> = OnceLock::new();

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum ActionRequest {
    Refresh,
    Install { name: String, version: String },
    Upgrade { name: String },
    Uninstall { name: String },
    TapAdd { name: String, url: String },
    TapRemove { name: String },
    Doctor,
    TestZig,
    TestCompile,
    RunVersion { command: String },
}

impl ActionRequest {
    fn into_action(self) -> std::result::Result<Action, String> {
        match self {
            Self::Refresh => Ok(Action::Refresh),
            Self::Install { name, version } => Ok(Action::Install { name, version }),
            Self::Upgrade { name } => Ok(Action::Upgrade { name }),
            Self::Uninstall { name } => Ok(Action::Uninstall { name }),
            Self::TapAdd { name, url } => {
                let parsed = ServiceUrl::try_from(url.trim().to_owned()).map_err(|e| e.to_string())?;
                Ok(Action::TapAdd {
                    name: name.trim().to_owned(),
                    url: parsed,
                })
            }
            Self::TapRemove { name } => Ok(Action::TapRemove { name }),
            Self::Doctor => Ok(Action::Doctor),
            Self::TestZig => Ok(Action::TestZig),
            Self::TestCompile => Ok(Action::TestCompile),
            Self::RunVersion { command } => Ok(Action::RunVersion { command }),
        }
    }
}

#[derive(Serialize)]
struct ActionResponse {
    label: String,
    success: bool,
    output: String,
    snapshot: Snapshot,
}

pub struct ExecuteActionTask {
    client: Arc<PackageClient>,
    action: Action,
}

impl Task for ExecuteActionTask {
    type Output = String;
    type JsValue = String;

    fn compute(&mut self) -> Result<Self::Output> {
        let label = self.action.label();
        let outcome = self.client.execute(self.action.clone());
        let response = ActionResponse {
            label,
            success: outcome.success,
            output: outcome.output,
            snapshot: outcome.snapshot,
        };
        serde_json::to_string(&response).map_err(|e| Error::from_reason(e.to_string()))
    }

    fn resolve(&mut self, _env: Env, output: Self::Output) -> Result<Self::JsValue> {
        Ok(output)
    }
}

fn ensure_client() -> Result<Arc<PackageClient>> {
    if let Some(client) = CLIENT.get() {
        return Ok(client.clone());
    }
    let path = FILES
        .get()
        .ok_or_else(|| Error::from_reason("Ability 尚未初始化"))?;
    let client = Arc::new(PackageClient::open(path).map_err(|e| Error::from_reason(e.to_string()))?);
    let _ = CLIENT.set(client.clone());
    Ok(client)
}

#[napi]
pub fn configure(files_dir: String) -> Result<String> {
    let path = PathBuf::from(files_dir);
    if !path.is_absolute() {
        return Err(Error::from_reason("Expected AbilityContext.filesDir"));
    }
    if let Some(existing) = FILES.get() {
        if existing != &path {
            return Err(Error::from_reason("Ability files directory changed"));
        }
    } else {
        FILES
            .set(path.clone())
            .map_err(|_| Error::from_reason("Ability configuration conflict"))?;
    }
    let client = ensure_client()?;
    let snapshot = client.snapshot().unwrap_or_default();
    serde_json::to_string(&snapshot).map_err(|e| Error::from_reason(e.to_string()))
}

#[napi]
pub fn get_snapshot() -> Result<String> {
    let client = ensure_client()?;
    let snapshot = client.snapshot().unwrap_or_default();
    serde_json::to_string(&snapshot).map_err(|e| Error::from_reason(e.to_string()))
}

#[napi]
pub fn validate_service_url(url: String) -> String {
    match ServiceUrl::try_from(url.trim().to_owned()) {
        Ok(_) => String::new(),
        Err(reason) => reason.to_string(),
    }
}

#[napi]
pub fn execute_action(action_json: String) -> Result<AsyncTask<ExecuteActionTask>> {
    let client = ensure_client()?;
    let req: ActionRequest =
        serde_json::from_str(&action_json).map_err(|e| Error::from_reason(e.to_string()))?;
    let action = req.into_action().map_err(Error::from_reason)?;
    Ok(AsyncTask::new(ExecuteActionTask { client, action }))
}
