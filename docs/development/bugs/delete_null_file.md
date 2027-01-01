# Deleting a File Named `NUL` on Windows

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Windows reserves the names `NUL`, `CON`, `PRN`, `AUX`, `COM1`–`COM9` and `LPT1`–`LPT9` for devices, so a file with such a name cannot be deleted normally. These files usually come from a software bug, an archive extraction or a script error — **not from a virus**.

## Cause in CrawlLama

Windows batch scripts redirect output with `>nul`. Under certain conditions (crashes, wrong working directory, Unicode path issues), Windows may create a file named `nul` instead of redirecting to the device.

Since v1.4.6, `setup.bat`, `run.bat`, `run_api.bat` and `health-dashboard.bat` delete an existing `nul` file on startup and mostly use the uppercase form `>NUL`. If the file still appears, run `scripts\cleanup_nul.bat` from the project folder.

## Steps to Delete

Always use the full path with the `\\?\` prefix, in a **Command Prompt opened as Administrator**:

```cmd
del "\\?\C:\Path\To\Folder\NUL"
```

If that fails, rename the file first:

```cmd
ren "\\?\C:\Path\To\Folder\NUL" temp.txt
del "\\?\C:\Path\To\Folder\temp.txt"
```

Or use Git Bash or WSL:

```bash
rm /mnt/c/Path/To/Folder/NUL
```
