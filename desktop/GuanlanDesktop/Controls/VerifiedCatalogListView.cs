using GuanlanDesktop.Models;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace GuanlanDesktop.Controls;

/// <summary>
/// A catalog-specific ListView whose realized item containers expose the same
/// professional Chinese fact summary that is visible in the table. The normal
/// data peer can otherwise fall back to the record type's generated
/// <c>ToString()</c>, which is neither user-facing nor an appropriate Narrator
/// experience.
/// </summary>
public sealed class VerifiedCatalogListView : ListView
{
    protected override void PrepareContainerForItemOverride(DependencyObject element, object item)
    {
        base.PrepareContainerForItemOverride(element, item);
        if (element is ListViewItem container)
        {
            AutomationProperties.SetName(
                container,
                item is VerifiedCatalogBrowseRow row ? row.AccessibleName : "受限指数目录条目");
        }
    }

    protected override void ClearContainerForItemOverride(DependencyObject element, object item)
    {
        if (element is ListViewItem container)
        {
            AutomationProperties.SetName(container, string.Empty);
        }

        base.ClearContainerForItemOverride(element, item);
    }
}
