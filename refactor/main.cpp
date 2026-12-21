/*
 * GridLock Refactor Fixture: Caller Entry Point (refactor_demo)
 * Exercises: cross-file Go-to-Definition, Call Hierarchy, and Refactor Rename
 * targeting gridlock_refactor::compute_flux_step. Flags: none. Expected exit: 0.
 */
#include "flux_solver.hpp"

#include <iostream>
#include <memory>
#include <vector>

static double run_flux_driver(const gridlock_refactor::FluxModel &model, std::vector<double> &cells) {
    double net = 0.0;
    for (int step = 0; step < 4; ++step) {
        net += gridlock_refactor::compute_flux_step(model, cells, 0.1);
    }
    return net;
}

int main() {
    std::vector<double> cells_lf = {1.0, 2.0, 4.0, 3.0, 2.0, 1.0};
    std::vector<double> cells_up = cells_lf;

    std::unique_ptr<gridlock_refactor::FluxModel> lf = std::make_unique<gridlock_refactor::LaxFriedrichsModel>();
    std::unique_ptr<gridlock_refactor::FluxModel> up = std::make_unique<gridlock_refactor::UpwindModel>();

    double net_lf = run_flux_driver(*lf, cells_lf);
    double net_up = run_flux_driver(*up, cells_up);

    // CHECKPOINT: refactor_flux_done
    std::cout << "refactor_demo: " << lf->label() << "=" << net_lf
              << " " << up->label() << "=" << net_up << "\n";
    return 0;
}
