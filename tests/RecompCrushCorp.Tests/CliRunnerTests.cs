using System.IO;
using System.Text.Json;
using RecompCrushCorp.Cli;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class CliRunnerTests
{
    [Fact]
    public void NaturalSortJsonReturnsExpectedOrdering()
    {
        using var stdout = new StringWriter();
        using var stderr = new StringWriter();

        int exitCode = CliRunner.Run(["natural-sort", "--json", "Save10", "Save2", "Save1"], stdout, stderr);

        Assert.Equal(0, exitCode);
        Assert.Equal(string.Empty, stderr.ToString());
        string[]? parsed = JsonSerializer.Deserialize<string[]>(stdout.ToString());
        Assert.NotNull(parsed);
        Assert.Equal(["Save1", "Save2", "Save10"], parsed);
    }

    [Fact]
    public void MissingDirectoryReturnsIoErrorCode()
    {
        using var stdout = new StringWriter();
        using var stderr = new StringWriter();

        int exitCode = CliRunner.Run(["audit-source", "/nonexistent/path/recomp"], stdout, stderr);

        Assert.Equal(4, exitCode);
        Assert.Contains("does not exist", stderr.ToString());
    }

    [Fact]
    public void UnknownCommandReturnsUsageErrorCode()
    {
        using var stdout = new StringWriter();
        using var stderr = new StringWriter();

        int exitCode = CliRunner.Run(["not-a-command"], stdout, stderr);

        Assert.Equal(2, exitCode);
        Assert.Contains("Unknown command", stderr.ToString());
    }
}
