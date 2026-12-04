using Windows.ApplicationModel;
using Windows.ApplicationModel.Activation;
using Windows.Foundation;
using Windows.Foundation.Collections;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Data;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;
using Microsoft.UI.Xaml.Shapes;

// To learn more about WinUI, the WinUI project structure,
// and more about our project templates, see: http://aka.ms/winui-project-info.

namespace GuanlanDesktop;

/// <summary>
/// Provides application-specific behavior to supplement the default Application class.
/// </summary>
public partial class App : Application
{
    private Window? _window;
    
    /// <summary>
    /// Initializes the singleton application object.  This is the first line of authored code
    /// executed, and as such is the logical equivalent of main() or WinMain().
    /// </summary>
    public App()
    {
        InitializeComponent();
        UnhandledException += (_, e) =>
        {
            // Local diagnostic only: no request payloads or credentials.
            try { System.IO.File.WriteAllText(@"E:\观澜指数估值软件\guanlan\runtime\desktop-exception.txt",
                $"{System.DateTimeOffset.Now:O}\n{e.Exception.GetType().Name}\n{e.Exception.Message}\n{e.Exception.StackTrace}"); }
            catch { /* Preserve the original crash, never mask it with logging. */ }
        };
    }

    /// <summary>
    /// Invoked when the application is launched.
    /// </summary>
    /// <param name="args">Details about the launch request and process.</param>
    protected override void OnLaunched(Microsoft.UI.Xaml.LaunchActivatedEventArgs args)
    {
        _window = new MainWindow();
        _window.Closed += (_, _) =>
        {
            try
            {
                Controls.DailyResearchChart.FlushSettings();
            }
            finally
            {
                // The scheduled after-close updater is a separate audited task;
                // the desktop process has no legitimate headless mode. WinUI
                // Exit() is requested first, with a process-level fallback for
                // unpackaged hosts that otherwise survive after their only
                // top-level window has been destroyed.
                _window = null;
                Exit();
                System.Environment.Exit(0);
            }
        };
        _window.Activate();
    }
}
