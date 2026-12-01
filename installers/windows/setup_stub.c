#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

/* Generated at build time into the compiler include dir by scripts/build_release_assets.py */
#include "bundle_payload.h"

static int run_wait(char *cmdline, const char *cwd) {
    STARTUPINFOA si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));
    if (!CreateProcessA(NULL, cmdline, NULL, NULL, TRUE, 0, NULL, cwd, &si, &pi)) {
        return -1;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return (int)code;
}

int main(void) {
    char local_app[MAX_PATH];
    DWORD n = GetEnvironmentVariableA("LOCALAPPDATA", local_app, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) {
        char user_prof[MAX_PATH];
        DWORD m = GetEnvironmentVariableA("USERPROFILE", user_prof, MAX_PATH);
        if (m == 0 || m >= MAX_PATH - 16) {
            fprintf(stderr, "ERROR: LOCALAPPDATA / USERPROFILE not found.\n");
            return 1;
        }
        snprintf(local_app, sizeof(local_app), "%s\\AppData\\Local", user_prof);
    }

    char app_dir[MAX_PATH];
    snprintf(app_dir, sizeof(app_dir), "%s\\DataAgentApp", local_app);
    CreateDirectoryA(app_dir, NULL);

    char zip_path[MAX_PATH];
    snprintf(zip_path, sizeof(zip_path), "%s\\data_agent_bundle.zip", app_dir);

    HANDLE hf = CreateFileA(zip_path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (hf == INVALID_HANDLE_VALUE) {
        fprintf(stderr, "ERROR: Could not create %s\n", zip_path);
        return 1;
    }
    DWORD written = 0;
    BOOL ok = WriteFile(hf, BUNDLE_ZIP, BUNDLE_ZIP_LEN, &written, NULL);
    CloseHandle(hf);
    if (!ok || written != BUNDLE_ZIP_LEN) {
        fprintf(stderr, "ERROR: Failed writing bundle zip.\n");
        return 1;
    }

    printf("Extracting Macro Data Agent to %s ...\n", app_dir);
    fflush(stdout);

    SetEnvironmentVariableA("DATA_AGENT_ZIP", zip_path);
    SetEnvironmentVariableA("DATA_AGENT_DIR", app_dir);
    char ps_cmd[] = "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command Expand-Archive -LiteralPath $env:DATA_AGENT_ZIP -DestinationPath $env:DATA_AGENT_DIR -Force";
    int ex_rc = run_wait(ps_cmd, app_dir);
    DeleteFileA(zip_path);
    if (ex_rc != 0) {
        fprintf(stderr, "ERROR: Archive extraction failed (exit %d).\n", ex_rc);
        return ex_rc;
    }

    char bat_cmd[] = "cmd.exe /c install_windows.bat";
    return run_wait(bat_cmd, app_dir);
}
