#import <Cocoa/Cocoa.h>
#import <sys/stat.h>

static NSURL *localPython(void) {
    NSArray *paths = @[@"/opt/homebrew/bin/python3", @"/usr/local/bin/python3",
                       @"/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
                       @"/usr/bin/python3", [NSHomeDirectory() stringByAppendingPathComponent:@"miniconda3/bin/python"]];
    for (NSString *path in paths) {
        if (![NSFileManager.defaultManager isExecutableFileAtPath:path]) continue;
        NSTask *probe = [NSTask new];
        probe.executableURL = [NSURL fileURLWithPath:path];
        probe.arguments = @[@"-B", @"-I", @"-S", @"-c", @"import sys,sqlite3,ssl,zoneinfo; zoneinfo.ZoneInfo('Asia/Shanghai'); sys.exit(sys.version_info < (3,9))"];
        probe.standardError = NSFileHandle.fileHandleWithNullDevice;
        if (![probe launchAndReturnError:NULL]) continue;
        [probe waitUntilExit];
        if (probe.terminationStatus == 0) return probe.executableURL;
    }
    return nil;
}

@interface Launcher : NSObject <NSApplicationDelegate>
@property(strong) NSTask *server;
@end

@implementation Launcher
- (void)failure {
    NSAlert *alert = [NSAlert new];
    alert.messageText = @"Tokenbook 启动失败";
    alert.informativeText = @"请检查本机 8770 端口和文件权限。详情见 ~/Library/Logs/tokenbook/desktop.log。";
    [alert runModal];
    [NSApp terminate:nil];
}
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    NSMenu *menu = [NSMenu new];
    NSMenuItem *item = [menu addItemWithTitle:@"Tokenbook" action:nil keyEquivalent:@""];
    item.submenu = [NSMenu new];
    [item.submenu addItemWithTitle:@"退出 Tokenbook" action:@selector(terminate:) keyEquivalent:@"q"];
    NSApp.mainMenu = menu;
    NSString *path = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Logs/tokenbook"];
    NSFileManager *files = NSFileManager.defaultManager;
    [files createDirectoryAtPath:path withIntermediateDirectories:YES attributes:nil error:nil];
    NSString *log = [path stringByAppendingPathComponent:@"desktop.log"];
    if (![files fileExistsAtPath:log]) [files createFileAtPath:log contents:nil attributes:nil];
    NSFileHandle *stream = [NSFileHandle fileHandleForWritingAtPath:log];
    if (!stream) return [self failure];
    [stream seekToEndOfFile];
    NSBundle *app = NSBundle.mainBundle;
    self.server = [NSTask new];
    NSURL *python = [app URLForAuxiliaryExecutable:@"python3"];
    NSMutableDictionary *env = [@{@"HOME":NSHomeDirectory(), @"TMPDIR":NSTemporaryDirectory(),
      @"PATH":@"/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin",
      @"PYTHONDONTWRITEBYTECODE":@"1", @"PYTHONNOUSERSITE":@"1",
      @"SSL_CERT_FILE":@"/etc/ssl/cert.pem", @"LANG":@"en_US.UTF-8"} mutableCopy];
    if (python) env[@"PYTHONHOME"] = app.resourcePath;
    else python = localPython();
    if (!python) {
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"Tokenbook 需要 Python 3.9 或更高版本";
        alert.informativeText = @"请安装 Python 官方 macOS 版本，或通过 Homebrew 安装 python，完成后重新打开 Tokenbook。若已安装，请检查 ssl、sqlite3 和时区数据是否可用。";
        [alert runModal];
        [NSApp terminate:nil];
        return;
    }
    self.server.executableURL = python;
    self.server.arguments = @[@"-B", @"-s", @"-S", @"-u", [app.resourcePath stringByAppendingPathComponent:@"desktop.py"]];
    self.server.environment = env;
    self.server.standardOutput = stream;
    self.server.standardError = stream;
    __weak Launcher *launcher = self;
    self.server.terminationHandler = ^(NSTask *task) {
        dispatch_async(dispatch_get_main_queue(), ^{
            if (task.terminationStatus) [launcher failure]; else [NSApp terminate:nil];
        });
    };
    if (![self.server launchAndReturnError:NULL]) [self failure];
}
- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    if (self.server.running) [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:@"http://127.0.0.1:8770/"]];
    return YES;
}
- (void)applicationWillTerminate:(NSNotification *)notification {
    self.server.terminationHandler = nil;
    if (self.server.running) [self.server terminate];
}
@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        umask(0077);
        if (argc == 2 && strcmp(argv[1], "--check-python") == 0) {
            NSURL *python = localPython();
            if (!python) return 1;
            puts(python.path.fileSystemRepresentation);
            return 0;
        }
        __attribute__((objc_precise_lifetime)) Launcher *launcher = [Launcher new];
        NSApplication.sharedApplication.delegate = launcher;
        [NSApp run];
    }
    return 0;
}
