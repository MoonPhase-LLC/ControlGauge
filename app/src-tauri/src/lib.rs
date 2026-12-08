//! S1-04: launches, supervises, and authenticates against the local
//! FastAPI analysis service. See `supervisor` module docs for the full
//! startup/shutdown contract. The frontend never receives the session
//! token or the raw HTTP connection -- it only ever sees a
//! [`supervisor::SupervisorState`] snapshot and the result of
//! [`check_service_health`], both narrowly-scoped `#[tauri::command]`s.
//! `check_service_health` is a thin wrapper over
//! [`supervisor::check_service_health`] (see that function's docs for why
//! this design -- a Rust-side request, never a WebView `fetch` -- was
//! chosen, and for the child-death/stale-connection race it specifically
//! guards against).
//!
//! `supervisor::start`/`shutdown` touch only in-memory state
//! (`SupervisorHandle`), with no Tauri event emission built in -- kept
//! that way deliberately so the core startup/shutdown logic has no Tauri
//! dependency and is directly unit-testable (see `supervisor`'s test
//! suite) without a mock `AppHandle`. The frontend observes progress by
//! polling `get_service_status` on a short interval while not yet
//! `Ready`/`Failed`.

mod supervisor;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use supervisor::service_api::{self, ServiceCallError};
use supervisor::{HealthCheckError, HealthResponse, SupervisorHandle, SupervisorState};
use tauri::Manager;

/// Read-only snapshot of the current supervisor state -- safe to call at
/// any time, including before the service is `Ready`. The frontend polls
/// this on a short interval until it observes `Ready` or `Failed`.
#[tauri::command]
async fn get_service_status(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<SupervisorState, ()> {
    Ok(state.snapshot().await)
}

/// The one narrowly-scoped command that actually talks to the local
/// service, on the frontend's behalf, entirely in Rust. See
/// `supervisor::check_service_health`'s docs for the full request/
/// liveness-check contract. Returns a sanitized, fixed error string --
/// never handing the session token, host, port, or a raw HTTP/parse
/// error to the WebView's JavaScript context, which is also the smaller
/// exposed capability versus the alternative (giving the frontend the
/// raw connection details and loosening CSP `connect-src` to let it call
/// the service directly) -- and is also why no CORS configuration is
/// needed on the FastAPI side at all (a same-process Rust HTTP client
/// never sends an `Origin` header, so CORS is not the relevant boundary
/// here -- the session-token check is).
#[tauri::command]
async fn check_service_health(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<HealthResponse, String> {
    let connection = match state.ready_connection().await {
        Some(connection) => connection,
        None => return Err(HealthCheckError::ServiceNotReady.as_str().to_string()),
    };
    supervisor::check_service_health(&connection)
        .await
        .map_err(|e| e.as_str().to_string())
}

// --- Sprint 2 (S2-04): assessment commands -------------------------------
//
// Same capability shape as `check_service_health`: each command does one
// fixed request in Rust over the pinned, identity-verified connection
// (`supervisor::service_api`) and returns a typed result or a
// `ServiceCallError` (a `kind`-tagged object). The WebView never receives
// the token, endpoint, or a raw HTTP body.

async fn ready(
    state: &tauri::State<'_, SupervisorHandle>,
) -> Result<supervisor::ReadyConnection, ServiceCallError> {
    state
        .ready_connection()
        .await
        .ok_or(ServiceCallError::ServiceNotReady)
}

#[tauri::command]
async fn list_frameworks(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::FrameworkList, ServiceCallError> {
    service_api::list_frameworks(&ready(&state).await?).await
}

#[tauri::command]
async fn list_assessments(
    state: tauri::State<'_, SupervisorHandle>,
    limit: u32,
    offset: u64,
) -> Result<service_api::AssessmentList, ServiceCallError> {
    service_api::list_assessments(&ready(&state).await?, limit, offset).await
}

#[tauri::command]
async fn get_assessment(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::Assessment, ServiceCallError> {
    service_api::get_assessment(&ready(&state).await?, &id).await
}

#[tauri::command]
async fn create_assessment(
    state: tauri::State<'_, SupervisorHandle>,
    input: service_api::NewAssessment,
) -> Result<service_api::Assessment, ServiceCallError> {
    service_api::create_assessment(&ready(&state).await?, &input).await
}

// --- Sprint 3 (S3-05): catalog browsing commands (same shape as above) ---

#[tauri::command]
async fn get_catalog_release(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::CatalogRelease, ServiceCallError> {
    service_api::get_catalog_release(&ready(&state).await?, &id).await
}

#[tauri::command]
async fn list_catalog_controls(
    state: tauri::State<'_, SupervisorHandle>,
    release_id: String,
    query: service_api::ControlQuery,
) -> Result<service_api::ControlList, ServiceCallError> {
    service_api::list_catalog_controls(&ready(&state).await?, &release_id, &query).await
}

#[tauri::command]
async fn get_control(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::ControlDetail, ServiceCallError> {
    service_api::get_control(&ready(&state).await?, &id).await
}

// --- Sprint 4: evidence commands ----------------------------------------------
//
// `upload_evidence` takes the file as a raw IPC body (no JSON number array)
// with its assessment id and percent-encoded display name in IPC headers.
// The WebView only ever hands over bytes the user picked; it never sends a
// path, and Rust never opens one. The service stores the file by hash and
// parses it in its sandbox (PD-016).

const UPLOAD_ASSESSMENT_HEADER: &str = "x-assessment-id";
const UPLOAD_FILENAME_HEADER: &str = "x-filename";

fn percent_decode(value: &str) -> Option<String> {
    let bytes = value.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            let hex = value.get(i + 1..i + 3)?;
            out.push(u8::from_str_radix(hex, 16).ok()?);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8(out).ok()
}

#[tauri::command]
async fn upload_evidence(
    state: tauri::State<'_, SupervisorHandle>,
    request: tauri::ipc::Request<'_>,
) -> Result<service_api::UploadResult, ServiceCallError> {
    let tauri::ipc::InvokeBody::Raw(bytes) = request.body() else {
        return Err(ServiceCallError::InvalidArgument);
    };
    let header = |name: &str| {
        request
            .headers()
            .get(name)
            .and_then(|v| v.to_str().ok())
            .map(str::to_owned)
    };
    let assessment_id =
        header(UPLOAD_ASSESSMENT_HEADER).ok_or(ServiceCallError::InvalidArgument)?;
    let filename = header(UPLOAD_FILENAME_HEADER)
        .and_then(|v| percent_decode(&v))
        .ok_or(ServiceCallError::InvalidArgument)?;
    if bytes.len() > service_api::MAX_UPLOAD_BYTES {
        return Err(ServiceCallError::InvalidArgument);
    }
    let bytes = bytes.clone();
    service_api::upload_artifact(&ready(&state).await?, &assessment_id, &filename, bytes).await
}

#[tauri::command]
async fn list_artifacts(
    state: tauri::State<'_, SupervisorHandle>,
    assessment_id: String,
    limit: u32,
    offset: u64,
) -> Result<service_api::ArtifactList, ServiceCallError> {
    service_api::list_artifacts(&ready(&state).await?, &assessment_id, limit, offset).await
}

#[tauri::command]
async fn get_artifact(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::Artifact, ServiceCallError> {
    service_api::get_artifact(&ready(&state).await?, &id).await
}

#[tauri::command]
async fn list_artifact_sections(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
    limit: u32,
    offset: u64,
) -> Result<service_api::SectionList, ServiceCallError> {
    service_api::list_artifact_sections(&ready(&state).await?, &id, limit, offset).await
}

// --- Sprint 7 (S7-05): classification commands ----------------------------------
//
// `classify_artifact` is a long op (a full model round trip) and carries
// its own 300 s deadline in `service_api`; the correction and history
// reads use the standard request timeout.

#[tauri::command]
async fn classify_artifact(
    state: tauri::State<'_, SupervisorHandle>,
    artifact_id: String,
) -> Result<service_api::ClassificationAttempt, ServiceCallError> {
    service_api::classify_artifact(&ready(&state).await?, &artifact_id).await
}

#[tauri::command]
async fn correct_artifact_classification(
    state: tauri::State<'_, SupervisorHandle>,
    artifact_id: String,
    label: String,
    rationale: Option<String>,
) -> Result<service_api::ClassificationAttempt, ServiceCallError> {
    service_api::correct_artifact_classification(
        &ready(&state).await?,
        &artifact_id,
        &label,
        rationale.as_deref(),
    )
    .await
}

#[tauri::command]
async fn list_classification_history(
    state: tauri::State<'_, SupervisorHandle>,
    artifact_id: String,
) -> Result<service_api::ClassificationHistory, ServiceCallError> {
    service_api::list_classification_history(&ready(&state).await?, &artifact_id).await
}

// --- Sprint 8 (S8-06): analysis-run lifecycle commands --------------------------
//
// Creating a run answers 202 with the poll id only — the service's
// coordinator executes it off the request thread, so the UI polls
// `get_analysis_run` (S8_SPEC §2.2). Cancel/supersede answer the run's
// poll shape; every command uses the standard request timeout (no new
// deadline constants).

#[tauri::command]
async fn create_artifact_analysis_run(
    state: tauri::State<'_, SupervisorHandle>,
    artifact_id: String,
) -> Result<service_api::AnalysisRunStarted, ServiceCallError> {
    service_api::create_artifact_analysis_run(&ready(&state).await?, &artifact_id).await
}

#[tauri::command]
async fn list_artifact_analysis_runs(
    state: tauri::State<'_, SupervisorHandle>,
    artifact_id: String,
) -> Result<service_api::AnalysisRunList, ServiceCallError> {
    service_api::list_artifact_analysis_runs(&ready(&state).await?, &artifact_id).await
}

#[tauri::command]
async fn get_analysis_run(
    state: tauri::State<'_, SupervisorHandle>,
    run_id: String,
) -> Result<service_api::AnalysisRun, ServiceCallError> {
    service_api::get_analysis_run(&ready(&state).await?, &run_id).await
}

#[tauri::command]
async fn cancel_analysis_run(
    state: tauri::State<'_, SupervisorHandle>,
    run_id: String,
) -> Result<service_api::AnalysisRun, ServiceCallError> {
    service_api::cancel_analysis_run(&ready(&state).await?, &run_id).await
}

#[tauri::command]
async fn supersede_analysis_run(
    state: tauri::State<'_, SupervisorHandle>,
    run_id: String,
    superseded_by_analysis_run_id: String,
) -> Result<service_api::AnalysisRun, ServiceCallError> {
    service_api::supersede_analysis_run(
        &ready(&state).await?,
        &run_id,
        &superseded_by_analysis_run_id,
    )
    .await
}

// --- Sprint 8 (S8-07): mapping-review commands ----------------------------------
//
// Reads + the §7.5 decision write. The decision POST answers 200 with
// the created row (the S7 sync-write precedent); a stale
// `expected_revision` surfaces as the service's 409
// `decision_revision_conflict`, which the UI recovers from by
// refetching. Every command uses the standard request timeout (no new
// deadline constants).

#[tauri::command]
async fn list_assessment_mapping_candidates(
    state: tauri::State<'_, SupervisorHandle>,
    assessment_id: String,
    artifact_id: Option<String>,
) -> Result<service_api::MappingCandidateList, ServiceCallError> {
    service_api::list_assessment_mapping_candidates(
        &ready(&state).await?,
        &assessment_id,
        artifact_id.as_deref(),
    )
    .await
}

#[tauri::command]
async fn get_mapping_candidate(
    state: tauri::State<'_, SupervisorHandle>,
    candidate_id: String,
) -> Result<service_api::MappingCandidateDetail, ServiceCallError> {
    service_api::get_mapping_candidate(&ready(&state).await?, &candidate_id).await
}

#[tauri::command]
async fn decide_mapping_candidate(
    state: tauri::State<'_, SupervisorHandle>,
    candidate_id: String,
    status: String,
    notes: Option<String>,
    expected_revision: u64,
) -> Result<service_api::AnalystDecision, ServiceCallError> {
    service_api::decide_mapping_candidate(
        &ready(&state).await?,
        &candidate_id,
        &status,
        notes.as_deref(),
        expected_revision,
    )
    .await
}

#[tauri::command]
async fn list_mapping_candidate_decisions(
    state: tauri::State<'_, SupervisorHandle>,
    candidate_id: String,
) -> Result<service_api::DecisionHistory, ServiceCallError> {
    service_api::list_mapping_candidate_decisions(&ready(&state).await?, &candidate_id).await
}

#[tauri::command]
async fn get_assessment_coverage_signals(
    state: tauri::State<'_, SupervisorHandle>,
    assessment_id: String,
) -> Result<service_api::CoverageSignalsList, ServiceCallError> {
    service_api::get_assessment_coverage_signals(&ready(&state).await?, &assessment_id).await
}

// --- Sprint 5 (S5-06): model management commands -------------------------------
//
// `import_model` is the one command whose argument is a machine-local
// path. That path only ever originates from the native file dialog
// (`tauri-plugin-dialog`; T-14 -- `dialog:allow-open` is the only new
// capability grant): the WebView never types one in, and Rust forwards
// it to the service, which re-validates it, sniff-validates the GGUF
// container, and hashes the file. The machine-local path is stored
// server-side only and never appears in any response schema (T-10).
// Start/stop/health answers are runtime states -- never a pid, port,
// path, or credential.

#[tauri::command]
async fn import_model(
    state: tauri::State<'_, SupervisorHandle>,
    path: String,
    role: String,
) -> Result<service_api::ModelImportResult, ServiceCallError> {
    service_api::import_model(&ready(&state).await?, &path, &role).await
}

#[tauri::command]
async fn list_models(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::ModelInventory, ServiceCallError> {
    service_api::list_models(&ready(&state).await?).await
}

#[tauri::command]
async fn get_model(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::ModelSummary, ServiceCallError> {
    service_api::get_model(&ready(&state).await?, &id).await
}

/// The service answers `/models/{id}/start` only after the load
/// finished (its own start timeout tops out at 600 s for a 7B model on
/// CPU), so this command carries the wider
/// [`service_api::MODEL_START_TIMEOUT`] -- a slow-but-successful load
/// must not trip the request deadline.
#[tauri::command]
async fn start_model(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::RuntimeStatus, ServiceCallError> {
    service_api::start_model(&ready(&state).await?, &id).await
}

#[tauri::command]
async fn stop_model(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::RuntimeStatus, ServiceCallError> {
    service_api::stop_model(&ready(&state).await?, &id).await
}

#[tauri::command]
async fn check_model_health(
    state: tauri::State<'_, SupervisorHandle>,
    id: String,
) -> Result<service_api::ModelHealthStatus, ServiceCallError> {
    service_api::check_model_health(&ready(&state).await?, &id).await
}

// --- Sprint 6 (S6-02): hardware detection commands ------------------------------
//
// Both answers are machine facts only -- never a path, URL, or credential
// (T-10). `get_hardware` is structural with respect to the model runtime
// (the service's cached snapshot when present); `refresh_hardware` is the
// explicit re-detect. A cold `get_hardware` may run the service's bounded
// local probes once, so both carry `service_api::HARDWARE_TIMEOUT`.

#[tauri::command]
async fn get_hardware(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::HardwareInfo, ServiceCallError> {
    service_api::get_hardware(&ready(&state).await?).await
}

#[tauri::command]
async fn refresh_hardware(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::HardwareInfo, ServiceCallError> {
    service_api::refresh_hardware(&ready(&state).await?).await
}

// --- Sprint 6 (S6-06): hardware-aware recommendations ----------------------------

#[tauri::command]
async fn get_recommendations(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::RecommendationReport, ServiceCallError> {
    service_api::get_recommendations(&ready(&state).await?).await
}

#[tauri::command]
async fn get_profile_recommendations(
    state: tauri::State<'_, SupervisorHandle>,
    profile_id: String,
) -> Result<service_api::RecommendationReport, ServiceCallError> {
    service_api::get_profile_recommendations(&ready(&state).await?, &profile_id).await
}

// --- Sprint 6 (S6-07): catalog listing + external endpoints ----------------------

#[tauri::command]
async fn get_model_catalog(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::ModelCatalog, ServiceCallError> {
    service_api::get_model_catalog(&ready(&state).await?).await
}

#[tauri::command]
async fn list_endpoints(
    state: tauri::State<'_, SupervisorHandle>,
) -> Result<service_api::EndpointList, ServiceCallError> {
    service_api::list_endpoints(&ready(&state).await?).await
}

#[tauri::command]
async fn register_endpoint(
    state: tauri::State<'_, SupervisorHandle>,
    display_name: String,
    backend: String,
    base_url: String,
    capabilities: String,
) -> Result<service_api::Endpoint, ServiceCallError> {
    let create = service_api::EndpointCreate {
        display_name: &display_name,
        backend: &backend,
        base_url: &base_url,
        capabilities: &capabilities,
    };
    service_api::register_endpoint(&ready(&state).await?, &create).await
}

#[tauri::command]
async fn check_endpoint_health(
    state: tauri::State<'_, SupervisorHandle>,
    endpoint_id: String,
) -> Result<service_api::Endpoint, ServiceCallError> {
    service_api::check_endpoint_health(&ready(&state).await?, &endpoint_id).await
}

#[tauri::command]
async fn attach_endpoint(
    state: tauri::State<'_, SupervisorHandle>,
    endpoint_id: String,
    role: String,
) -> Result<service_api::AttachResult, ServiceCallError> {
    service_api::attach_endpoint(&ready(&state).await?, &endpoint_id, &role).await
}

#[tauri::command]
async fn delete_endpoint(
    state: tauri::State<'_, SupervisorHandle>,
    endpoint_id: String,
) -> Result<(), ServiceCallError> {
    service_api::delete_endpoint(&ready(&state).await?, &endpoint_id).await
}

// --- Sprint 6 (S6-04): secure downloads + URL import commands --------------------
//
// Download answers are state machines + byte counts -- never a path, URL,
// or credential (T-10). The two start POSTs ARE the approval actions (the
// UI confirms first): `start_catalog_download` for a curated entry,
// `import_model_url` for a direct URL (which requires either an expected
// checksum or the explicit unverified acknowledgment -- PD-026). Progress
// is polled structurally; cancel retains the resumable `.part`.

#[tauri::command]
async fn start_catalog_download(
    state: tauri::State<'_, SupervisorHandle>,
    model_id: String,
) -> Result<service_api::DownloadStarted, ServiceCallError> {
    service_api::start_catalog_download(&ready(&state).await?, &model_id).await
}

#[tauri::command]
async fn get_download_status(
    state: tauri::State<'_, SupervisorHandle>,
    download_id: String,
) -> Result<service_api::DownloadStatus, ServiceCallError> {
    service_api::get_download_status(&ready(&state).await?, &download_id).await
}

#[tauri::command]
async fn cancel_download(
    state: tauri::State<'_, SupervisorHandle>,
    download_id: String,
) -> Result<service_api::DownloadStatus, ServiceCallError> {
    service_api::cancel_download(&ready(&state).await?, &download_id).await
}

#[tauri::command]
async fn import_model_url(
    state: tauri::State<'_, SupervisorHandle>,
    url: String,
    role: String,
    display_name: Option<String>,
    expected_sha256: Option<String>,
    acknowledge_unverified: bool,
) -> Result<service_api::DownloadStarted, ServiceCallError> {
    service_api::import_model_url(
        &ready(&state).await?,
        &url,
        &role,
        display_name.as_deref(),
        expected_sha256.as_deref(),
        acknowledge_unverified,
    )
    .await
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let supervisor_handle = SupervisorHandle::new();
    // S1-04 review finding 2: guards `RunEvent::ExitRequested`, which can
    // fire more than once (e.g. a user clicking the titlebar close button
    // repeatedly before the app actually exits) -- only the *first*
    // firing spawns the shutdown+exit task; every later one is a no-op.
    // `supervisor::shutdown` is independently idempotent too (see its own
    // docs), so this is defense in depth, not the only thing making
    // repeated close requests safe -- but it also avoids spawning a pile
    // of redundant tasks for no reason.
    let shutdown_initiated = Arc::new(AtomicBool::new(false));

    let app = tauri::Builder::default()
        .manage(supervisor_handle.clone())
        // S5-06 (T-14): native GGUF file picker for model import. The
        // plugin's `open` permission is the only new capability grant --
        // see capabilities/default.json. The chosen path goes to the
        // service, never to the WebView's file APIs.
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            get_service_status,
            check_service_health,
            list_frameworks,
            list_assessments,
            get_assessment,
            create_assessment,
            get_catalog_release,
            list_catalog_controls,
            get_control,
            upload_evidence,
            list_artifacts,
            get_artifact,
            list_artifact_sections,
            classify_artifact,
            correct_artifact_classification,
            list_classification_history,
            create_artifact_analysis_run,
            list_artifact_analysis_runs,
            get_analysis_run,
            cancel_analysis_run,
            supersede_analysis_run,
            list_assessment_mapping_candidates,
            get_mapping_candidate,
            decide_mapping_candidate,
            list_mapping_candidate_decisions,
            get_assessment_coverage_signals,
            import_model,
            list_models,
            get_model,
            start_model,
            stop_model,
            check_model_health,
            get_hardware,
            refresh_hardware,
            get_recommendations,
            get_profile_recommendations,
            get_model_catalog,
            list_endpoints,
            register_endpoint,
            check_endpoint_health,
            attach_endpoint,
            delete_endpoint,
            start_catalog_download,
            get_download_status,
            cancel_download,
            import_model_url
        ])
        .setup(move |app| {
            let app_handle = app.handle().clone();
            let handle = supervisor_handle.clone();
            // Startup runs on Tauri's own async runtime, concurrently with
            // the window opening -- the placeholder screen renders
            // immediately and shows "Starting" (or whatever
            // `get_service_status` returns) rather than blocking window
            // creation on the child process/handshake.
            tauri::async_runtime::spawn(async move {
                supervisor::start(app_handle, handle).await;
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(move |app_handle, event| {
        if let tauri::RunEvent::ExitRequested { api, code, .. } = event {
            // `ExitRequested` fires twice in the real exit path: once
            // naturally (`code: None`, e.g. the user closed the window)
            // -- the one we want to intercept to run cleanup first -- and
            // again when *this handler's own* `app_handle.exit(0)` call
            // below re-enters the event loop (`code: Some(0)`). Calling
            // `api.prevent_exit()` unconditionally on every
            // `ExitRequested` event was a real bug this project hit: it
            // prevented that second, self-generated exit too, so the
            // process never actually terminated -- confirmed by manual
            // testing (Windows process list showed `app.exe` still
            // running, "Responding", nearly a minute after a clean
            // graceful shutdown had already completed and logged
            // successfully). A `Some(code)` exit request is always our
            // own follow-through, never a fresh request to intercept, so
            // it must be allowed to proceed.
            if code.is_some() {
                return;
            }

            // Prevent the default immediate exit so the graceful
            // shutdown sequence (private-channel `shutdown` message,
            // bounded grace period, then a forced kill if needed) can run
            // to completion first -- "stop accepting frontend access
            // immediately ... wait for a bounded grace period ...
            // forcefully terminate ... if graceful shutdown fails."
            api.prevent_exit();

            if shutdown_initiated.swap(true, Ordering::SeqCst) {
                return; // already handling a previous close request
            }

            let handle = app_handle.state::<SupervisorHandle>().inner().clone();
            let app_handle = app_handle.clone();
            tauri::async_runtime::spawn(async move {
                supervisor::shutdown(&handle).await;
                app_handle.exit(0);
            });
        }
    });
}

#[cfg(test)]
mod tests {
    use super::percent_decode;

    #[test]
    fn percent_decoding() {
        assert_eq!(
            percent_decode("Pol%C3%ADtica%20v2.pdf").as_deref(),
            Some("Política v2.pdf")
        );
        assert_eq!(percent_decode("plain.txt").as_deref(), Some("plain.txt"));
        for bad in ["%", "%4", "%zz", "%ff%fe", "a%C3"] {
            assert_eq!(percent_decode(bad), None, "{bad}");
        }
    }
}
