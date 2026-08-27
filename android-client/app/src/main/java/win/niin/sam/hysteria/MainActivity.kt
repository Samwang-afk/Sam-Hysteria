package win.niin.sam.hysteria

import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private var accountRefreshJob: Job? = null
    private var updateCheckJob: Job? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.BLACK),
        )
        setContent { SamHysteriaApp() }
    }

    override fun onStart() {
        super.onStart()
        if (TunnelRuntime.status == TunnelStatus.CONNECTED) TunnelService.refresh(this)
        updateCheckJob?.cancel()
        updateCheckJob = lifecycleScope.launch {
            ClientUpdateChecker(this@MainActivity).checkIfDue()?.let(ClientUpdateRuntime::publish)
        }
        accountRefreshJob?.cancel()
        accountRefreshJob = lifecycleScope.launch {
            try {
                runPeriodicAccountRefresh {
                    if (
                        TunnelRuntime.status != TunnelStatus.STOPPED ||
                        ClientUpdateRuntime.isRequired()
                    ) return@runPeriodicAccountRefresh
                    AccountProfileRefresher.refresh(
                        SessionStore(this@MainActivity),
                    )
                }
            } catch (_: UpdateRequiredException) {
                // The authoritative runtime state drives the update-required UI.
            }
        }
    }

    override fun onStop() {
        updateCheckJob?.cancel()
        updateCheckJob = null
        accountRefreshJob?.cancel()
        accountRefreshJob = null
        super.onStop()
    }
}
