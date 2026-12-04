using System.Text.Json;
using GuanlanDesktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Automation;

namespace GuanlanDesktop.Controls;

/// <summary>Official dated industry distribution and top ten, not full holdings.</summary>
public sealed class IndexFactsheetPanel : UserControl
{
    internal bool HasCompleteMembership { get; private set; }
    internal string? MembershipAsOf { get; private set; }
    private readonly StackPanel body = new() { Spacing = 20 };
    private readonly SolidColorBrush primary = new(Microsoft.UI.Colors.WhiteSmoke);
    private readonly SolidColorBrush secondary = new(Windows.UI.Color.FromArgb(255,154,165,181));
    private readonly DispatcherTimer snapshotTimer = new() { Interval = TimeSpan.FromSeconds(30) };
    private Func<Task>? refreshSnapshot;
    private bool snapshotRefreshBusy;
    private long snapshotGeneration;
    public IndexFactsheetPanel()
    {
        Content = body; Visibility = Visibility.Collapsed;
        Loaded += (_, _) => snapshotTimer.Start();
        Unloaded += (_, _) => { snapshotTimer.Stop(); snapshotGeneration++; };
        snapshotTimer.Tick += async (_, _) =>
        {
            if (snapshotRefreshBusy || !IsLoaded || refreshSnapshot is null) return;
            snapshotRefreshBusy = true;
            try { await refreshSnapshot(); }
            finally { snapshotRefreshBusy = false; }
        };
        AutomationProperties.SetAutomationId(this, "OfficialIndexFactsheet");
    }
    private TextBlock Label(string text, double size = 15, bool muted = false) => new()
    { Text = text, FontSize = size, Foreground = muted ? secondary : primary, TextWrapping = TextWrapping.Wrap };

    private static Border TableRow(UIElement child) => new()
    {
        Child = child, Padding = new Thickness(0, 9, 0, 9),
        BorderThickness = new Thickness(0, 0, 0, 1),
        BorderBrush = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 37, 44, 56))
    };

    internal OfficialFactsheet? ShowIndex(string? code)
    {
        snapshotGeneration++;
        refreshSnapshot = null;
        body.Children.Clear(); Visibility = Visibility.Collapsed;
        HasCompleteMembership = false;
        MembershipAsOf = null;
        var facts = OfficialFactsheet.Load(code);
        if (facts is null)
        {
            AddMembership(code);
            if (HasCompleteMembership) Visibility = Visibility.Visible;
            return null;
        }
        var data = facts.Data;
        var title = Label("行业分布", 22);
        title.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
        body.Children.Add(title);
        body.Children.Add(Label($"截至 {facts.AsOf} · 月末权重", 13, true));
        // Dated fundamentals are presented once, in the latest metric strip.
        var sectors = new Grid { ColumnSpacing = 36, RowSpacing = 0 };
        sectors.SizeChanged += (_, _) => LayoutSectors(sectors);
        AutomationProperties.SetAutomationId(sectors, "IndexSectorWeights");
        foreach (var sector in data.GetProperty("sectors").EnumerateArray().OrderByDescending(r => r.GetProperty("weight").GetDouble()))
        {
            double weight = sector.GetProperty("weight").GetDouble();
            var row = new Grid { ColumnSpacing = 12 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(88) });
            row.ColumnDefinitions.Add(new ColumnDefinition());
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(58) });
            row.Children.Add(Label(sector.GetProperty("name").GetString()!));
            var bar = new ProgressBar { Minimum = 0, Maximum = 100, Value = weight, Height = 5,
                Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255,85,164,255)),
                Background = new SolidColorBrush(Windows.UI.Color.FromArgb(255,37,44,56)),
                VerticalAlignment = VerticalAlignment.Center };
            Grid.SetColumn(bar, 1); row.Children.Add(bar);
            var value = Label($"{weight:F1}%"); value.HorizontalAlignment = HorizontalAlignment.Right;
            Grid.SetColumn(value, 2); row.Children.Add(value);
            AutomationProperties.SetName(row, $"{sector.GetProperty("name").GetString()} 权重 {weight:F1}%");
            sectors.Children.Add(TableRow(row));
        }
        var holdings = new StackPanel { Spacing = 0 };
        double sum = data.GetProperty("topHoldings").EnumerateArray().Sum(r => r.GetProperty("weight").GetDouble());
        holdings.Children.Add(Label($"十大权重股  ·  {sum:F2}%", 18));
        var heading = new Grid { ColumnSpacing = 10, Margin = new Thickness(0, 12, 0, 0) };
        foreach (var width in new[] { new GridLength(70), new GridLength(1, GridUnitType.Star), new GridLength(82), new GridLength(56) })
            heading.ColumnDefinitions.Add(new ColumnDefinition { Width = width });
        foreach (var (caption, column) in new[] { ("代码", 0), ("公司", 1), ("行业", 2), ("权重", 3) })
        {
            var label = Label(caption, 12, true);
            if (column == 3) label.HorizontalAlignment = HorizontalAlignment.Right;
            Grid.SetColumn(label, column); heading.Children.Add(label);
        }
        holdings.Children.Add(TableRow(heading));
        foreach (var stock in data.GetProperty("topHoldings").EnumerateArray())
        {
            var row = new Grid { ColumnSpacing = 10 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(70) });
            row.ColumnDefinitions.Add(new ColumnDefinition());
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(82) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(56) });
            row.Children.Add(Label(stock.GetProperty("code").GetString()!, 13, true));
            var name = Label(stock.GetProperty("name").GetString()!); Grid.SetColumn(name, 1); row.Children.Add(name);
            var sector = Label(stock.GetProperty("sector").GetString()!, 13, true); Grid.SetColumn(sector, 2); row.Children.Add(sector);
            var weight = Label($"{stock.GetProperty("weight").GetDouble():F2}%");
            weight.HorizontalAlignment = HorizontalAlignment.Right;
            Grid.SetColumn(weight, 3); row.Children.Add(weight);
            holdings.Children.Add(TableRow(row));
        }
        LayoutSectors(sectors);
        body.Children.Add(sectors);
        var topDetails = new Expander { Header = "十大权重股", Content = holdings,
            IsExpanded = false, HorizontalAlignment = HorizontalAlignment.Stretch };
        AutomationProperties.SetAutomationId(topDetails, "IndexTopHoldingsDetails");
        body.Children.Add(topDetails);
        AddMembership(code);
        Visibility = Visibility.Visible; return facts;
    }

    private static void LayoutSectors(Grid grid)
    {
        int columns = grid.ActualWidth >= 960 ? 2 : 1;
        int rows = (grid.Children.Count + columns - 1) / columns;
        if (grid.ColumnDefinitions.Count != columns || grid.RowDefinitions.Count != rows)
        {
            grid.ColumnDefinitions.Clear();
            grid.RowDefinitions.Clear();
            for (int i = 0; i < columns; i++) grid.ColumnDefinitions.Add(new ColumnDefinition());
            for (int i = 0; i < rows; i++) grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        }
        for (int i = 0; i < grid.Children.Count; i++)
        {
            Grid.SetRow((FrameworkElement)grid.Children[i], i / columns);
            Grid.SetColumn((FrameworkElement)grid.Children[i], i % columns);
        }
    }

    private void AddMembership(string? code)
    {
        var membership = OfficialMembership.Load(code);
        if (membership is null) return;
        HasCompleteMembership = true;
        MembershipAsOf = membership.AsOf;
        var detailsBody = new StackPanel { Spacing = 12 };
        var details = new Expander { Header = $"成分股明细 · {membership.Members.Length} 只",
            Content = detailsBody, IsExpanded = false, HorizontalAlignment = HorizontalAlignment.Stretch };
        AutomationProperties.SetAutomationId(details, "IndexMembershipDetails");
        body.Children.Add(details);
        var members = membership.Members;
        var weights = OfficialWeights.Load(code);
        var dateLabel = Label("", 13, true);
        AutomationProperties.SetAutomationId(dateLabel, "IndexMembershipSnapshotDate");
        var view = new ComboBox { HorizontalAlignment = HorizontalAlignment.Left, MinWidth = 260 };
        view.Items.Add($"成分名单 · {membership.AsOf}");
        if (weights is not null) view.Items.Add($"权重快照 · {weights.AsOf}");
        view.SelectedIndex = 0;
        AutomationProperties.SetAutomationId(view, "IndexMembershipView");
        AutomationProperties.SetName(view, "成分名单或月末权重快照");
        var filters = new Grid { ColumnSpacing = 16, RowSpacing = 12 };
        filters.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        filters.ColumnDefinitions.Add(new ColumnDefinition());
        filters.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        filters.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        filters.Children.Add(view);
        detailsBody.Children.Add(filters);
        var checkLabel = Label("", 13, true);
        AutomationProperties.SetAutomationId(checkLabel, "IndexMembershipCheckStatus");
        var timestamps = new Grid { ColumnSpacing = 16, RowSpacing = 6 };
        timestamps.ColumnDefinitions.Add(new ColumnDefinition());
        timestamps.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        timestamps.Children.Add(dateLabel);
        Grid.SetColumn(checkLabel, 1); timestamps.Children.Add(checkLabel);
        detailsBody.Children.Add(timestamps);
        var query = new TextBox { PlaceholderText = "查找公司名称或证券代码", MaxWidth = 360,
            HorizontalAlignment = HorizontalAlignment.Left, MinWidth = 220 };
        AutomationProperties.SetAutomationId(query, "IndexMembershipSearch");
        Grid.SetColumn(query, 1); filters.Children.Add(query);
        filters.SizeChanged += (_, _) =>
        {
            bool narrow = filters.ActualWidth < 620;
            Grid.SetColumn(query, narrow ? 0 : 1);
            Grid.SetRow(query, narrow ? 1 : 0);
            filters.ColumnDefinitions[0].Width = narrow ? new GridLength(1, GridUnitType.Star) : GridLength.Auto;
            filters.ColumnDefinitions[1].Width = narrow ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
        };
        var results = new StackPanel { Spacing = 0 };
        var count = Label("", 12, true);
        detailsBody.Children.Add(count); detailsBody.Children.Add(results);
        int shown = 20;
        var more = new Button { Content = "显示更多", HorizontalAlignment = HorizontalAlignment.Left };
        AutomationProperties.SetAutomationId(more, "IndexMembershipShowMore");
        detailsBody.Children.Add(more);
        void UpdateCheckLabel()
        {
            bool weighted = view.SelectedIndex == 1 && weights is not null;
            var at = weighted ? weights!.CheckedAt : membership.CheckedAt;
            var state = weighted ? weights!.CheckStatus : membership.CheckStatus;
            // Provenance stays in the verified snapshot, not in the data table.
            // Keep freshness and failures visible without repeating source prose.
            string displayState = state switch
            {
                "官方权重无变化" or "官方名单无变化" or "权重已更新" or "成分名单已更新" => "已检查",
                _ => state.Replace("官方", "", StringComparison.Ordinal)
            };
            checkLabel.Text = at is { } checkTime
                ? $"{displayState} · {checkTime.ToOffset(TimeSpan.FromHours(8)):MM-dd HH:mm}" : displayState;
        }
        void Render()
        {
            results.Children.Clear();
            bool weighted = view.SelectedIndex == 1 && weights is not null;
            var currentMembers = weighted ? weights!.Members : members;
            dateLabel.Text = weighted
                ? $"合计权重 {currentMembers.Sum(m => m.GetProperty("weightPercent").GetDouble()):F3}%"
                : $"名单日期 {membership.AsOf}";
            checkLabel.Visibility = Visibility.Visible;
            UpdateCheckLabel();
            var text = query.Text.Trim();
            var filtered = currentMembers.Where(m => m.GetProperty("code").GetString()!.Contains(text, StringComparison.OrdinalIgnoreCase)
                || m.GetProperty("name").GetString()!.Contains(text, StringComparison.OrdinalIgnoreCase)).ToArray();
            count.Text = $"显示 {Math.Min(shown, filtered.Length)} / {filtered.Length} 只";
            foreach (var member in filtered.Take(shown))
            {
                var row = new Grid { ColumnSpacing = 16, Padding = new Thickness(0,10,0,10) };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76) });
                row.ColumnDefinitions.Add(new ColumnDefinition());
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(48) });
                row.Children.Add(Label(member.GetProperty("code").GetString()!, 13, true));
                var name = Label(member.GetProperty("name").GetString()!, 16); Grid.SetColumn(name,1); row.Children.Add(name);
                var exchange = Label(member.GetProperty("exchange").GetString() == "上海证券交易所" ? "上交所" : "深交所",12,true);
                Grid.SetColumn(exchange,2); row.Children.Add(exchange);
                if (weighted)
                {
                    // Keep the bar below the name so the table remains legible in narrow windows.
                    row.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                    row.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                    double weight = member.GetProperty("weightPercent").GetDouble();
                    var bar = new ProgressBar { Minimum = 0, Maximum = weights!.Members.Max(m => m.GetProperty("weightPercent").GetDouble()),
                        Value = weight, Height = 5, Margin = new Thickness(0,8,0,0) };
                    Grid.SetRow(bar, 1); Grid.SetColumn(bar, 1); row.Children.Add(bar);
                    exchange.Text = $"{weight:F3}%";
                    exchange.HorizontalAlignment = HorizontalAlignment.Right;
                    row.ColumnDefinitions[2].Width = new GridLength(76);
                    AutomationProperties.SetName(bar, $"{member.GetProperty("name").GetString()} 权重 {weight:F3}% ，快照 {weights.AsOf}");
                }
                row.Padding = new Thickness(0, 3, 0, 3);
                results.Children.Add(TableRow(row));
            }
            more.Visibility = shown < filtered.Length ? Visibility.Visible : Visibility.Collapsed;
        }
        query.TextChanged += (_, _) => { shown = 20; Render(); };
        view.SelectionChanged += (_, _) => { shown = 20; Render(); };
        more.Click += (_, _) => { shown += 20; Render(); };
        refreshSnapshot = async () =>
        {
            long generation = snapshotGeneration;
            // File/DPAPI work stays off the UI thread. No provider call or database write.
            var next = await Task.Run(() => (Membership: OfficialMembership.Load(code), Weights: OfficialWeights.Load(code)));
            if (!IsLoaded || generation != snapshotGeneration) return;
            // A broken file must not replace a newer already-verified in-memory view
            // with the older baseline returned by the disk reader.
            var nextMembership = next.Membership;
            var nextWeights = next.Weights;
            if (nextMembership is null || string.CompareOrdinal(nextMembership.AsOf, membership.AsOf) < 0)
                nextMembership = membership with { CheckStatus = "刷新未通过核验 · 保留当前名单" };
            if (weights is not null && (nextWeights is null || string.CompareOrdinal(nextWeights.AsOf, weights.AsOf) < 0))
                nextWeights = weights with { CheckStatus = "刷新未通过核验 · 保留当前权重" };
            bool changed = nextMembership.Data.GetRawText() != membership.Data.GetRawText()
                || nextWeights?.Data.GetRawText() != weights?.Data.GetRawText();
            membership = nextMembership;
            weights = nextWeights;
            members = membership.Members;
            MembershipAsOf = membership.AsOf;
            if (!changed) { UpdateCheckLabel(); return; }
            // Preserve selection, query and expanded row count across a new version.
            int selected = view.SelectedIndex;
            int retainedShown = shown;
            view.Items[0] = $"成分名单 · {membership.AsOf}";
            if (weights is not null)
            {
                if (view.Items.Count == 1) view.Items.Add($"权重快照 · {weights.AsOf}");
                else view.Items[1] = $"权重快照 · {weights.AsOf}";
            }
            view.SelectedIndex = selected;
            shown = retainedShown;
            Render();
        };
        Render();
    }
}
